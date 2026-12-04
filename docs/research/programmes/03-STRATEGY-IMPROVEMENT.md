# Programme 03 — Strategy improvement: every leg pulls its own weight

> **Doc status:** `unknown` · category `evidence` · last verified `2026-10-14` · registered in [`../../DOCUMENT-INDEX.md`](../../DOCUMENT-INDEX.md) · lane `P3-STRATEGY-PROGRAMME` (dispatched by Manager Session 2026-10-14 from the operator's weekly planning) · map: [`RESEARCH-MAP.md`](RESEARCH-MAP.md) row **P3** · roadmap `M21` + `M22` + `M27` + `L-LADDER` · **Tier-1 document: it proposes tests. Every config, roster or param change it leads to is Tier-3, needs an evidence record, and goes through the manager.**

Numbers marked MEASURED were measured in this lane on 2026-10-14 from the file or command named beside them. Re-run the command rather than quoting the figure. Seeds: [`.claude/skills/perf-followup/SKILL.md`](../../../.claude/skills/perf-followup/SKILL.md) (the four tracks), `comms/reviews/performance-review-20261010-191000.json` and its follow-up record `comms/perf_followup/perf-followup-20261010-191000.json`, `research/THEMES.yaml`, `research/queue/PLANNING.md`, `docs/roadmap/milestones.yaml`.

## Idea note 2026-12-04 (lane ML-PRIMARY, relayed by Manager Session 2026-12-04c) — XLV long, a sector-ETF trend candidate (NOT AUTHORED)

**Observation (desk packet history rows, not a test result):** XLV long forward base rates read strongly positive at long horizons: 15m h26 +0.745 R and 4h h30 +0.932 R (n about 970), geometry_prior long +0.145 (n 148). These are the packet's own point-in-time rows over its lookback, gross of nothing the packet does not already net (it nets the round-trip cost), and over ONE sample window.

**Why this is an idea and not a lead:** the positive rows may be the sample's uptrend, i.e. drift any long position on XLV would have earned. A unit worth authoring must beat a MATCHED buy-and-hold / drift baseline (same symbol, same window, same exposure time) net of the full cost stack, with its decision rule registered before the run, on data disjoint from the window that suggested it (the operating plan's rule: a number measured only over the grading window never promotes). No unit exists, none is queued, and nothing changes in any roster; this note is where the idea lives until a plan slot or a programme review calls for it.

**To author when called:** a sector-ETF trend-following family test (XLV first; the other SPDR sectors as the population so a single-symbol uptrend cannot carry it), a drift baseline arm, a disjoint out-of-time read, the cost stack from `execution_costs.resolve_cost_policy`, and an ~80% lower bound > 0 on net R per trade as the rule's shape.

## Programme review 2026-12-02 (lane PROGRAMME-REVIEW-20261202) — TRADING track

Population: `research_ops_checks.py --kind programme_review --since 7d` at 2026-12-02T18:12Z: 3,374 units read (0 unreadable), 1,115 result rows in the window, **540 units with rows** (163 pass / 209 fail / 96 indeterminate / 10 no-action / 62 no verdict yet). 132 carry a programme field (P1 15, P2 68, P3 33, P5 3, P6 10, P8 3); the 408 that do not are assigned by what they ask: symbol twins 123, walk-forward lever sweeps 94, holdout re-runs 20, exit re-runs 22, stage0 13 → P3; timeframe twins 44 → P7; ml_health 40 → P2; infra 12 → P6; new_strategy_prop 5 → P5; macro 2 → P4. **P3 in the window:** 33 programmed units (5 pass, 21 fail, 7 indeterminate) plus the unprogrammed cluster this review assigns here (symbol twins 123: 55 pass / 39 fail / 29 ind; walk-forward lever sweeps 94: 16 pass / 42 fail / 11 ind / 25 no verdict; holdout re-runs 20; exit re-runs 22).

**What was learned**
- **Confirmed single-leg levers are waiting on the config step, not on research.** cooldown_bars 16 on the 2h crypto pullback family held on pre-development XRP history (RQ-20261124-bd30-04) and on a disjoint symbol, ADA (RQ-20261128-bd30-06); spy_pullback_1h long-only held on 2017-03..2018-05 (RQ-20261125-0838-06). Neither is in `config/strategies.yaml` (read 2026-12-02; qqq's long-only is). Both go to Thursday as data-backed Tier-3 proposals (row THURSDAY-TIER3-SURVIVORS-W49).
- **Twin discoveries confirm at a third to a half, and they cluster.** Twin holdouts graded since 11-25: 14 pass / 16 fail / 11 indeterminate (n 41). Six of the 14 passes are GDX or GLD twins of three different parents (spy, qqq, tlt pullback 1h) on the same 2025-26 window — one gold-trend effect, not six discoveries. The donchian passes cluster on BTC / AVAX / ADA. Belief: the effective number of independent twin discoveries this week is closer to 5 than 14.
- **A walk-forward "PASS" can be a losing leg trading less.** All four ict_scalp entry-sweep holdouts confirmed displacement_atr_mult_hi, and every best arm is still net-negative (ict_scalp_5m −145.2 R, n 453 → −65.8 R, n 222). 8 of the 14 sweep PASS rows this week are of this kind. The arms now differ (5 distinct argvs, no omitted levers), so the no-op bug that RESEARCH-LEVER-ARM-NOOP was filed for looks fixed in effect; what remains is that the template grades a loss cut as an edge (row **RESEARCH-TPL-LOSE-LESS-CLAUSE**).
- **The generator reached a new family, but only one.** All 19 roster walk-forward units emitted since 11-26 that name a non-entry/exit family name *direction*; timeframe, symbol_set, sizing_vs_cost, session and regime_gating are still never emitted (RESEARCH-LEVER-FAMILY-REACH is marked done).

**Failed tests — diagnosis.** ict_scalp sweeps: *idea* (no gross edge at the entry; monotone in trade count) — next is a gross-edge read on the 7e69-04 disjoint twin corpus, never another entry sweep. xsec-crypto (f1a5-02 BTC hedge, ae71-01 daily) and movement-capture (f1a5-03 US-open, af11-01 60 perps): *idea*, every family read → family-review records. Twin fails: *regime / window* for the gold cluster vs *noise*; test is the pre-development read.

**Answered:** spy long-only side filter (PASS, pre-dev); cooldown 16 transfer (PASS, ada); xsec short-leg treatment (FAIL); movement-capture symbol set (FAIL). **Retired:** none; FAMILY-REVIEW-C-W49 carries xsec-crypto and movement-capture. **Unlocked:** P3-PR1202-gold-twin-cluster-predev (GDX hourly 2016-2024 now exists, RQ-20261130-9d4c-01), P3-PR1202-ict-scalp-trade-less.

**Next 3–4 weeks**
| # | Test / row | Decision it changes | PASS → | FAIL → | Cost | Pre-mortem |
|---|---|---|---|---|---|---|
| 1 | Tier-3: cooldown_bars 16 (xrp, ada pullback 2h); spy long-only | whether three legs trade the confirmed config | declare + mirror tests | — | manager | the confirmations used the leg's fee-only harness (verify the cost stack in the record first) |
| 2 | P3-PR1202-gold-twin-cluster-predev | whether a gold leg is a candidate or a regime artefact | P8 / Tier-3 candidate | regime-labelled episode for P2 | runner | GLD hourly pre-2016 not available; read on daily if the leg is 1d |
| 3 | P3-PR1202-ict-scalp-trade-less | whether the ict_scalp family gets a review or a cost lever | cost family next | family-review record | runner | the twin corpus was built for a different cost stack |
| 4 | RESEARCH-TPL-LOSE-LESS-CLAUSE | whether net-negative arms stop reading as passes | — | — | build | the clause also hides genuine cost-reducing levers on positive legs (it only bites when best net ≤ 0) |
| 5 | FAMILY-REVIEW-C-W49 (xsec-crypto, movement-capture) | whether two research subjects stop iterating | — | — | authoring | power: weekly xsec has few independent periods; the record must say so |

**Feeds:** P3 → P2: the gold-cluster pre-dev FAIL (if it fails) is a labelled regime episode for REGIME-PROGRAM; cooldown 16 is a candidate feature (bars-since-last-signal) for D3. P3 → P1: any declared lever is exit-processed. P6 → P3: GDX SIP hourly history unblocks the gold pre-dev read.

## Mid-week re-plan 2026-11-19 (lane PROGRAMME-REPLAN-20261119) — TRADING track, iteration loop only

**Population:** the regime / direction lever cells graded 2026-11-17..19: 9e1a (top-vol skip, 7 legs), 9e1b (cold-vol skip,
6), 9e1c (ADX ceiling, 3), the b2f1 direction cells and abab-47..50, plus the trend_donchian_1h LONG twins abab-69..72.

**Learned.**
- *The top-vol skip helps the long-only daily index trend legs, and only at the extreme decile*: scha VH90 +3.2 R (6 of 6), splg
  VH90 +2.2 R (4 of 6); VH80 fails on both. Read across the family, not leg by leg: the next nodes test it on spy / qqq / iwm /
  qld with a registered family rule (>= 3 of 4).
- *Vol is the wrong regime axis for the commodity legs that lost on both tails* (mgc_pullback_1d, uso_trend_1h, tlt_pullback_1h).
  Removing either tail cost R. The untested axes are trend state (HTF SMA) and trend strength (ADX ceiling); nodes for both.
- *mhg_pullback_1d improves when EITHER tail is removed* (VH90 +6.6, VL20 +7.7). That is a mid-vol band hypothesis, tested as
  BAND on pre-dev history.
- *A fixed direction is not an edge on trend_donchian_1h*: the BTC LONG-only lead (abab-48) held on ETH, failed on SOL and BNB,
  and XRP passed SHORT. That is 1 of 4 in the lead's direction, which reads as BTC drift. The slope-conditioned side (DS, +78 R on
  BTC) is the hypothesis that explains both ETH-long and XRP-short; four twin nodes test it with a >= 3-of-4 family rule.
- *Dead levers were being graded FAIL* (abab-47, side-filter on a long-only leg). The grader is fixed. trend_donchian,
  trend_donchian_sol and uso_trend_1h are long_only, and trend_donchian_xrp_adx25 is short-only, so direction cannot be read on
  those four.

**Next (nodes authored, after: [] -> due).** Confirmations: mhg BAND (pre-dev 2008-18), mgc_pullback AX50 (pre-dev), scha VH90 (IJR
twin), splg VH90 (RSP twin), mgc_trend_1h VL30 (SLV twin), qqq_trend_long DS (pre-dev 2006-18), trend_donchian_1h DS on four
twins. Iterations: the trend-long family VH test (4 legs), mgc_pullback HTF gate, uso / tlt ADX ceiling, gdx vol skips on the
long history, trend_donchian session. Each node names its decision, both branches and its pre-mortem in why_this_matters.

## Programme review 2026-11-25 (lane PROGRAMME-REVIEW-20261125) — TRADING track

Population: `research_ops_checks.py --kind programme_review --since 7d` at 2026-11-25T18:25Z: 2,906 units read (0 unreadable), 953 result rows in the window, **534 units with rows** (graded: 142 pass / 261 fail / 78 indeterminate / 2 no-action / 19 ungraded). 312 carry a programme field, 222 do not; this review assigns the unprogrammed clusters by what they ask: live_strategy 161 → P3, ml_health 35 + regime 10 → P2, infra 11 → P6, new_strategy_prop 3 → P5. **P3 in the window:** 152 programmed units (61 pass, 80 fail, 5 ind, 6 ungraded) plus the unprogrammed live_strategy cluster (161: 31 pass / 78 fail / 17 ind / 35 ungraded or no-action), almost all the weekly generated roster-walkforward sweeps, assigned here.

**What was learned**
- **The iteration loop is turning but not learning on 39 of 57 testing legs** (iteration_orphans 11-25: 12 covered, 39 overdue, 6 orphan). Two mechanisms, both now rows:
  1. **No-op arms graded FAIL** — the weekly entry sweeps of all 8 ict_scalp legs (RQ-20261105-028..035, 23 result rows) passed identical argv to every arm: the stepped keys are ones `build_harness_cmd` omits, so every variant equals control A (e.g. 028: n 455, −146.97 R on all 5 arms) and the grader says FAIL. The lever map correctly kept entry *untested*, so nothing false entered the map, but the verdicts are void. Row **RESEARCH-LEVER-ARM-NOOP**.
  2. **The generator cannot reach 6 of 9 families** — `lever_design.next_lever` only offers families with a numeric config key or a `declared:` entry, so timeframe (34 legs), symbol_set (28), sizing_vs_cost (26), session (16), regime_gating (15) and direction (7) are never swept; 16 overdue legs have only those left and their weekly unit re-sweeps entry/exit. Row **RESEARCH-LEVER-FAMILY-REACH**.
- **Single-symbol leads mostly do not travel.** trend_donchian_1h slope-direction gate: 1 of 4 symbol holdouts PASS (ETH only; BNB/SOL/XRP FAIL). Trend-long top-vol skip: PASS on iwm and qqq, FAIL on spy and qld, and FAIL on the pre-development 2006-2018 window (RQ-20261119-010). Belief: the vol skip is a post-2018 equity-index effect on two of four ETFs, not a family property.
- **qqq_pullback_1h session skip confirmed on holdout** (RQ-20261118-001 PASS) — a Tier-3 declare candidate for the qqq packet.

**Failed tests: diagnosis.** trend_donchian_1h DS: *regime / symbol* (ETH-specific) vs *noise* (1 of 4 is within chance for a best-of selection); no further symbol twin — the leg goes to its family-review record (lever map has no remaining family). Trend-long VH: *regime / window* (fails pre-2018); the variant is none on the family — keep the iwm/qqq PASSes as discoveries needing their own pre-development read.

**Answered:** P3-ITER-qqq-pullback-1h-session-holdout (PASS); P3-RP1119-trend-donchian-1h-ds (1/4); P3-RP1119-trend-long-family-vh (2/4 + pre-dev FAIL). **Retired:** none (htf_pullback_trend_2h and trend_donchian_1h have every family read: family-review records due, retirement only through policy v3).

**Next 3–4 weeks** (every subject has two weeks written in `research/programmes/03-strategy-improvement.yaml` → `rollforward_2026_11_25`, derived from unit states and blockers)
| # | Test / row | Decision it changes | PASS → | FAIL → | Cost | Pre-mortem |
|---|---|---|---|---|---|---|
| 1 | RESEARCH-LEVER-ARM-NOOP (void + refuse omitted-key arms) | whether 8 ict_scalp legs' entry family is read at all | real entry sweeps | — | build (Tier 1) | other harnesses omit keys too (3 exit rows look identical) |
| 2 | RESEARCH-LEVER-FAMILY-REACH | whether 16 legs can iterate at all | timeframe / symbol_set sweeps emit | — | build | per-arm timeframe needs per-arm data fetch |
| 3 | qqq_pullback_1h session skip Tier-3 declare | qqq packet session filter | declare | — | proposal | the skip removes too few bars to matter live |
| 4 | Family-review records: htf_pullback_trend_2h, trend_donchian_1h | retirement proposal or the family the record names | — | — | authoring | a family is "tested" on a no-op or underpowered read |
| 5 | iwm/qqq top-vol skip pre-development reads | whether the VH skip is real on those two | proposal with two windows | discovery stays | runner | yfinance history too short for qqq pre-2006 |

**Feeds:** P3 → P1: none new. P3 → P2: direction (shorts lose gross on qqq and spy pullbacks) → D3 side question.

## Programme review 2026-11-18 (lane PROGRAMME-REVIEW-20261118) — TRADING track

Population: `research_ops_checks.py --kind programme_review --since 7d` at 2026-11-18T18:10Z — 2,528 units read (0 unreadable), 1,044 result rows in the window, **428 units with rows** (graded 7d: TRADING 85 pass / 160 fail / 28 ind / 34 no-action; MODEL 33 / 67 / 28; INFRA 11 pass); 256 of the 428 carry no `programme:` field and are assigned by what they ask in the record (`comms/research/programme_review/20261118.json` § analysis.unprogrammed).

**P3 in the window:** 42 programmed units (10 pass, 10 fail, 22 ungraded, mostly the weekly generated sweeps) plus the forming-bar re-measures (f251), assigned here.

**What was learned**
- **Two iteration-3 holdouts confirmed and one failed.** htf_pullback_trend_2h adx_min 30 confirmed on the closed bar (112-001). spy_pullback_1h's discovery-selected filter confirmed (112-003). trend_donchian_1h's declared config failed its holdout (112-002).
- **The closed-bar evidence of some legs does not hold on the forming bar.** In f251-01, htf_pullback_trend_2h and trend_donchian_1h both **fail** RULE-D1 on the bar live trades. htf therefore passed one holdout and failed the live-bar read in the same week: no promotion proposal until its arm is re-read on the forming bar. Survivors on the forming bar: trend_donchian_eth_4h, sol_4h, sol_prop, eth_pullback_2h, sol_pullback_2h. Equities (f251-02): 5 pass, 1 fail, 5 indeterminate (n<10 on 1d legs), 2 not attempted.
- **New-symbol 4h Donchian cells are an independent bet.** P3-Q8 Stage B (RQ-20261117-003) gives N_eff >= 3.0 of 8, so a pooled population-widening case for trend_donchian_eth_4h can go to the manager.

**Failed tests: diagnosis.** htf closed-bar PASS vs forming-bar FAIL is *harness / decision bar* (the edge depends on reading the closed bar), with *noise* as the rival. The variant is 112-001's arm on the forming-bar harness. trend_donchian_1h fails both reads, so its declared config is closed; the leg returns to entry diagnosis (session and regime_gating are untested).

**Answered:** P3-Q8-new-symbols, P3-ITER3 ×3. **Retired:** none. **Orphan authored:** `P3-ITER-qqq-pullback-1h-session-holdout` (session skip, select-then-confirm; spy declares skip 19,20).

**Next 3–4 weeks**
| # | Test | Decision it changes | PASS → | FAIL → | Cost | Pre-mortem |
|---|---|---|---|---|---|---|
| 1 | P3-Q1-live-bt-stage-b (blocked on LIVE-BT-STAGE-B, queued since 2026-10-16, no PR) | why real-money xrp/ada pullback run below backtest | fix the named gap | — | build | highest-money node, still waiting on a build nobody owns |
| 2 | htf_pullback_trend_2h AD30 on the forming bar | whether htf goes to a promotion proposal | proposal | the leg returns to diagnosis | runner | the forming-bar harness lacks the structure-exit removal |
| 3 | P3-ITER-qqq-pullback-1h-session-holdout | session lever in the qqq packet | Tier-3 declare | session family tested | runner 1 h | too few bars skipped to matter |
| 4 | trend_donchian_eth_4h pooled widening (N_eff PASS) | population widening on real money | Tier-3 case with its own population test | — | — | the six alts co-move with the live legs in drawdowns |
| 5 | Entry / filter / direction cells from the spec list | next untested family per leg | confirmation | tested at power | kaggle_cpu | see P1 |

## Programme review 2026-11-11 (lane PROGRAMME-REVIEW-20261111) — TRADING track

Population: units with a result row generated 2026-11-04T19:30Z..2026-11-11T19:30Z (`research_ops_checks.py --kind programme_review --since 7d`; 2,183 units read, 0 unreadable; 455 result rows): **311 units with rows** — 72 pass, 134 fail, 42 indeterminate, 5 no_action_warranted, 1 not_applicable, 57 with no unit verdict yet (28 ungraded). 119 carry a programme field (P1 38, P2 50, P3 14, P4 2, P5 9, P6 6, P7 0); **192 do not** (live_strategy 110, new_strategy_prop 37, ml_health 31, infra 11, timeframes 2, none 1) and are assigned below by what they ask. Every PASS is a discovery until its confirmation passes; batch denominators are from the packet's `batches`.

**P3 in the window:** 14 programmed units (5 pass, 5 fail, 4 ungraded) plus the unprogrammed live_strategy iteration work: the ict_scalp iteration-1 batch (78fc-44..-53), the M22 pairs honest-R batch (7d6c, 470a-12), the pullback-2h family walk-forward (b2f7-01) and the 4h pooled perps (73de-17/-18, which are P7 by what they ask).

**What was learned (beliefs, with evidence)**
- **The iteration-2 holdouts gave one new survivor and two clear no's.** tlt_pullback_1h CONFIRMED (RQ-20261104-003): discovery +113.8 R over n 433 with 4 of 4 folds, holdout +6.4 R over n 146. Expectancy on the holdout is only +0.044 R, which is thin. It is the fourth 1h ETF survivor after slv_trend_1h, uso_trend_1h and qqq_pullback_1h. spy_pullback_1h was NOT replicated (002): discovery +68.4 R with 4 of 4 folds, holdout -8.5 R over n 95. mgc_trend_1h on the dukascopy XAU proxy had no discovery (001: -122.8 R). Belief: the 1h ETF pullback edge is real on rates (TLT) and tech (QQQ) and has not held on SPY since 2024-09. Noise is a live competitor for SPY, since -8.5 R over 95 trades is about 1 sd.
- **On trend_donchian_1h and htf_pullback_trend_2h the structure exit, not the entry, was the cost.** NOSX turns trend_donchian_1h from -91.5 R into +14.5 R (005). AD30NX turns htf from -16.2 R into +20.0 R (004). Both legs lost the structure exit on 2026-11-05. NOSX is positive in only 3 of 6 folds and its latest fold is the worst (-20.7 R). AD30NX is positive in 5 of 6.
- **M22 pairs fail on the honest R scale, 4 of 4** (470a-12, 7d6c-01/-02/-03). This is the decision P3-M22-pairs-roster was waiting for. Its pre-registered branch on FAIL is "the retire case per pair through the manager" (config/pairs.yaml is the sleeve's own gate). Last week's call graded this as a proposal, not a retirement by this review.
- **ict_scalp iteration 1: two 5m legs found a passing arm (78fc-45 sol_5m, -47 avax_5m); the 15m legs found none (-48/-49/-50).** The 5m PASSes are discoveries and each needs ONE holdout.

**Failed first tests — diagnosis.** spy_pullback_1h: *regime / window* vs *noise*. The variant is a regime or side filter selected on discovery only (authored as P3-ITER3-spy-pullback-1h-regime-select-holdout). mgc_trend_1h: *idea on this proxy*. The leg has now failed on two feeds; its next iteration moves to the entry family (trend lookback). Research-ops owns it, and it is not authored here. Pairs: *idea at honest scale*. The R-scale fix landed, so this is a measured fail.

**Answered / unlocked / retired.** Answered: P3-ITER2-* (all five nodes, units RQ-20261104-001..005). Unlocked: three iteration-3 nodes (below). Retired: none by this review. The M22 retire case goes to the manager as Tier 3.

**Authored this review (3 nodes, `research/programmes/03-strategy-improvement.yaml`)**: P3-ITER3-trend-donchian-1h-declared-holdout, P3-ITER3-htf-pullback-trend-2h-ad30-holdout, P3-ITER3-spy-pullback-1h-regime-select-holdout. Each is a select-then-confirm holdout through `exit_lever_ablation.py --grade holdout`, with the rule registered 2026-11-11 before any run.

**Next 3–4 weeks (value-ranked)**

| node / unit | decision it changes | on PASS | on FAIL | cost | pre-mortem |
|---|---|---|---|---|---|
| Survivor promotion proposals: tlt/qqq/slv/uso 1h (manager, Tier 3; open since 2026-11-04) | whether four confirmed 1h ETF legs reach Stage 2 | mandate_resolver S1→S2 with mirror | — | proposal | qqq/tlt are `testing` on NO book (strategy_status.py), so they cannot even soak |
| P3-ITER3-htf-pullback-trend-2h-ad30-holdout | whether adx_min 30 is declared on htf | Tier-3 declare proposal | regime-gate family (73de-14) | runner 60 min | the 2024-26 holdout falls in the weak fold |
| P3-ITER3-trend-donchian-1h-declared-holdout | whether the structure-free leg has edge | promotion proposal | entry family (D55 moved closest) | runner 60 min | 3 of 6 folds: no_discovery on a 4-fold discovery |
| P3-ITER3-spy-pullback-1h-regime-select-holdout | whether SPY 1h is recoverable with ONE filter | Tier-3 declare of that filter | sizing/session families | runner 90 min | 5 arms on discovery, and the filter fits 2018-24 noise |
| P3-M22-pairs-roster retire case (manager) | whether the M22 sleeve keeps trading | — | per-pair retire through config/pairs.yaml | proposal | a pair passes at a different hedge window, but that is a new unit, not this case |
| ict_scalp sol_5m / avax_5m holdouts (research-ops) | whether either 5m arm is a candidate | confirm → exit-process | configuration closed | runner ×2 | the 5m cost drag eats the edge on the holdout |

**Feeds.** P3 → P1: every survivor (tlt/qqq/slv/uso 1h) is exit-processed before its proposal. P3 → P2: confirmed legs are labelled training rows. spy 1h's not-replicated holdout is a regime-change example for the D2 regime consumer.

## Programme review 2026-11-04 (lane PROGRAMME-REVIEW-20261104) — TRADING track

Population: units with a result row generated 2026-10-28T19:41Z..2026-11-04T19:41Z (`research_ops_checks.py --kind programme_review --since 7d`, 1,932 units read, 0 unreadable, 662 result rows): **447 units with rows** — 107 pass, 210 fail, 25 indeterminate, 11 no_action_warranted, 94 with no unit verdict yet (76 ungraded + 18 needs_review/null). 302 carry a programme field (P1 53, P2 54, P3 95, P4 24, P5 48, P6 18, P7 10), 145 do not (live_strategy 70, new_strategy_prop 32, infra 13, ml_health 13, timeframes 6, macro 5, regime 5, none 1) — assigned below by what they ask. Every PASS is a discovery until its confirmation passes.

**P3 in the window:** 95 units with `programme: P3` (36 pass, 45 fail, 2 indeterminate, 12 ungraded), plus most of the 70 unprogrammed `live_strategy` units (M20 sweeps, same-symbol reads), which are P3 by what they ask.

**The iteration loop (run first).** `iteration_orphans.py` (2026-11-04): strategy legs 57 subjects, 21 covered, **36 orphan**; ML models 9/9 covered; live-review classes 7, 2 covered, 5 orphan. Reading the orphans against the queue (RULE ONE: an orphan is "no LIVE iteration", not "never iterated"): **every one of the eight 1h/2h orphans I opened had a graded ITERATION 1 from batch 78fc (2026-11-01)** and nobody authored iteration 2. The loop turns; the second turn is what is missing. This review authors iteration 2 for five of them and names three as survivors.

**What was learned (beliefs, with evidence)**
- **For 1h US-ETF legs, the 365-day Yahoo record is the binding constraint and it misleads in both directions.** On the 8-year dukascopy lane (2018-06..2026-10-15, full cost stack: 0 fee + 5 bps slippage), slv_trend_1h (discovery n 316 +41.7 R, holdout n 104 +36.0 R), uso_trend_1h (n 197 +20.9 R / holdout n 75 +29.0 R) and qqq_pullback_1h (n 205 +38.1 R, 4 of 4 folds / holdout n 72 +11.4 R) all CONFIRMED (78fc-18/-19/-25; slv also 5a03-02). spy_pullback_1h and tlt_pullback_1h FAIL their 365d records but their 78fc arms imply the declared legs are positive over 8 years (about +66.7 R and +119.6 R, INFERRED from each arm's delta and net). 5 legs, 1 batch.
- **The 1h/2h BTC legs are not window artifacts — they lose at power.** trend_donchian_1h: n 1333, -88.2 R, 0 of 6 folds (78fc-43). htf_pullback_trend_2h: every arm negative; ADX 30 cuts the loss from about -83.5 R to -16.2 R with 6 of 6 folds better (78fc-33 PASS on the relative rule only).
- **Re-cost at the venue fee: the Donchian legs hold on the long window** (RQ-20261029-001 eth_4h breadth at 11.0 bps PASS; -003/-004/-005 trend_donchian / eth_prop / sol PASS at 11.0 bps over 2020-07..2026-10, 8 folds): the #20966 pass→fail flips were moving-window reads, not decay. No retirement case on those three.
- **Regime/entry levers on the 2h pullback family are leg-specific so far.** Transfers this week: ADX ceiling AX40/AX50 passed on eth_pullback_prop_2h (41cc-06) and on its transfers to sol/eth/xrp 2h (7b6f-06, c6fc-03/-05); top-vol skip VH80/VH90 passed on 4 of the transfers read (7b6f-15/-16/-22/-25) and failed on avax (7b6f-13 producer_failed, ungraded). Batch 7b6f: 25 units, 5 pass — a 1-in-5 pass rate on transfers is close to what selection noise alone produces at this multiplicity, so each pass needs its own holdout before it is a lever.

**Failed first tests — diagnosis.** trend_donchian_1h: *design/cost* (a 20-bar 1h channel trades too often for its move), with the declared structure exit and regime competing → P3-ITER2-trend-donchian-1h (D40/D55/ADX25/NOSX). htf_pullback_trend_2h: the ADX dose is still improving monotonically (25 → 30) → narrow the grid (AD35/AD40) and add direction/exit arms on top of AD30 → P3-ITER2-htf-pullback-trend-2h. mgc_trend_1h's iteration 1 FAIL was a *data-window* failure (series started 2024-06, the GC=F Yahoo cap) → re-run on dukascopy XAU/USD (P3-ITER2-mgc-trend-1h-dukascopy-holdout). spy/tlt 1h: *window* → ONE holdout each (P3-ITER2-*-holdout).

**Answered / unlocked / retired.** Answered: P3-Q8-recost-11bps-eth4h (PASS), P3-RECOST-flip-* ×3 (PASS, window drift), P3-L-slv-trend-1h-outlier (answered by 78fc-18: not a feed artifact). **Survivors** (promotion proposals, Tier 3, the manager's): slv_trend_1h, uso_trend_1h, qqq_pullback_1h. Retired: none.

**Next 3–4 weeks (value-ranked)**

| node / unit | decision it changes | on PASS | on FAIL | cost | pre-mortem |
|---|---|---|---|---|---|
| survivors slv/uso/qqq 1h → `mandate_resolver` S1→S2 (manager) | real-money (alpaca_live) promotion | Tier-3 proposal with mirror | stays testing | $0 | the resolver refuses on a missing field, not on the evidence |
| P3-ITER2-spy-pullback-1h-holdout, P3-ITER2-tlt-pullback-1h-holdout | survivor or back to diagnosis | promotion proposal | session / sizing_vs_cost arms next | cpu_light ~45 min each | the long-window positive is front-loaded in 2018–2021 |
| P3-ITER2-trend-donchian-1h | which lever family the leg iterates on | ONE confirmation | lever-exhaustion review candidate after the exit family | cpu_light ~70 min | every arm is still negative absolute (a relative pass only) |
| P3-ITER2-htf-pullback-trend-2h | whether an absolute edge exists | stage0 confirmation | next family; candidate for a family review | cpu_light ~60 min | ADX 35/40 starve n below 39 |
| P3-ITER2-mgc-trend-1h-dukascopy-holdout | survivor or back to diagnosis | promotion proposal | diagnosis on the futures-vs-spot proxy | cpu_light ~45 min | XAU/USD spot CFD is not the MGC future (roll, session) |
| P3-Q1-live-bt-stage-b (build LIVE-BT-STAGE-B, queued) | why xrp/ada 2h real money trade below backtest | — | — | build | still build-gated; 14 d+ with no movement |

**Feeds.** P3 → P2: the five survivor/holdout 1h ETF legs are a new population for the MODEL track's ETF work (labels, not gates). P3 → P1: every survivor is exit-processed before a declare (exit-refinement skill). P6 → P3: the evidence builder omits `skip_hours` for pullback legs (`regime_debt_matrix._PB_LEVER_FLAG`), so spy_pullback_1h's record measures the leg without its session filter — filed as a pipeline item.

## Programme review 2026-10-28 (lane PROGRAMME-REVIEW-20261028) — TRADING track

Population: research units with a result row generated 2026-10-21T19:30Z..2026-10-28T19:30Z (`research_ops_checks.py --kind programme_review --since 7d`, 1,480 units read, 0 unreadable): **445 units, 412 graded** (70 pass, 50 indeterminate, 292 fail), 285 with a programme field and 160 without (live_strategy 70, regime 27, ml_health 21, macro 20, infra 13, new_strategy_prop 8, none 1). This review assigns the 160 by what they ask, not by the field (map section). Every PASS below is a discovery until its confirmation unit passes. **Cost basis:** about 36 of the 70 PASS rows are crypto-harness runs charged 7.5 bps round-trip (MEASURED from each result's argv); only RQ-20261028-001 carried the measured Bybit-linear 11.0 bps. A lever A/B delta is nearly fee-neutral (both arms pay it); an absolute Stage-0 or breadth PASS is not.

**Graded in the window: 29 with `programme: P3`** (10 pass, 18 fail, 1 indeterminate), plus 70 unprogrammed `live_strategy`, 27 `regime` and 8 `new_strategy_prop` units, which this review splits: Stage-0 re-validations and desk entry units to P3, exit levers to P1.

**What was learned**
- **Donchian trend transfers across symbols as declared; 2h pullback does not.** At 7.5 bps `trend_donchian_eth_4h` cleared Stage 0 on basket A (`7c2b-06`, +442.9 R pooled, 6 of 6 cells), basket B (`1b57-03`) and basket C (`1b57-04`). `eth_prop` cleared A/B/C (`7c2b-10`, `1b57-01/-02`), `sol_4h` cleared A and B (`1b57-07/-08`), and `xrp_4h` cleared B (`1b57-05`) plus the 8-fold re-read of A (`1b57-09`). `xrp_pullback_2h` (`7c2b-08`, −21 R) and `ada_pullback_2h` (`7c2b-09`, −188 R) are negative on the new perps: their roster edge is symbol-specific. Counting: about 13 trend cells passed across 3 baskets and 4 configs, and the pullback cells failed, so this is a family pattern, not one lucky cell. **Caveat:** every one of these ran at 7.5 bps on Binance-proxy symbols, and the disjoint-window confirmation of the largest (`38be-02`) is INDETERMINATE at n 67.
- **The re-cost sweep (PR #20966) mostly measures window drift, not fee.** Of 5 bybit_1 flips at 11.0 bps, the 3 trend legs (`trend_donchian`, `trend_donchian_eth_prop`, `trend_donchian_sol`) stay positive at 11.0 on their OLD window, per the sweep's fee-isolated shift (0.61-1.40x of the predicted impact). The flip comes from the 365-day window moving 4-5 weeks. A rolling 365-day record cannot separate drift from decay, so the three diagnosis units below do. **The two scalps are a different case:** `ict_scalp_eth_15m` and `ict_scalp_xrp_15m` also FAILED a fresh disjoint window (`8a01-01/-02`) and the desk harness self-check (`8b01-01`). That is two independent instruments.
- **The soak-book 1d equity legs hold up.** `tlt_pullback_1d`, `tqqq_trend_long_1d` and `scha_trend_long_1d` re-validated on disjoint windows (`c56e-24/-25/-26`), the `tqqq` holdout passed (`be01-02`), and the four equity trend legs are at least 2 distinct bets (`RQ-20261022-008`, n_eff 3.02 of 4). A daily long-only Donchian on 12 cheap ETFs passes (`bda2-01`, T30 +57.5 R). The equity side is the healthiest part of the book's evidence.

**Failed first tests: diagnoses**

| FAIL cluster | likely cause | evidence | variant |
|---|---|---|---|
| pullback breadth (`7c2b-08/-09`, `7c2b-14`) | **idea at these params**: symbol fit | negative pooled sign on 6 perps | none; recorded on the roster-add decision (the 10-21 plan already said so) |
| trend-leg flips at 11.0 (#20966) | **regime / window** | fee-isolated shift keeps them positive | `P3-RECOST-flip-*` x3 (authored) |
| single-leg regime levers (`ae17`, `326f`, `3e41` vol/ADX) | **power**: absolute bar at n_B 68-430 | `P3-RG1025-lever-pooled` node | the pooled per-lever unit (node ready; research-ops) |
| ict_scalp fresh window (`8a01`) | **idea** (two instruments) | fresh-window FAIL plus a 11.0 bps flip | no variant; a **retirement-case proposal** goes to the manager (operator act) |

**Answered / unlocked / retired.** Answered: Q8 breadth for the 4h/1h trend family (at 7.5 bps) and for pullback (negative). Unlocked: the re-cost of breadth before any Stage B. Retired: nothing. The scalp retirement case is the operator's.

**Next 3-4 weeks**

| # | node | decision it changes | on PASS | on FAIL | cost | pre-mortem |
|---|---|---|---|---|---|---|
| 1 | `P3-Q8-recost-11bps-eth4h` (authored) | can ANY breadth PASS feed a re-entry case | eth_4h Stage B proceeds; other cells re-costed as they arrive | every 7.5-bps breadth PASS is re-run at 11.0 first | cpu_light, ~60 min | slippage/funding on thin alts are under-modelled even at 11.0 |
| 2 | `P3-RECOST-flip-trend-donchian` / `-eth-prop` / `-sol` (authored) | keep on floor vs open a retirement case | window drift: keep, no case | retirement-case proposal to the manager | cpu_light, ~30 min each | 8 folds over 6 years contain the 2021 bull run, flattering a decayed leg; the latest-fold read guards against that |
| 3 | `P3-Q1-live-bt-stage-b` (build `LIVE-BT-STAGE-B`, highest money) | why `xrp`/`ada` pullback trade below backtest on real money | — | — | build first | — |
| 4 | `P3-RG1025-lever-pooled` (ready) | strip or keep the per-leg regime lines | Tier-3 packet | strip proposal | research-ops authors | pooled legs differ in regime exposure |

## Programme review 2026-10-21 (lane RESEARCH-PROGRAMME-REVIEW-1021)

Population: units whose `grading.graded_at` is 2026-10-14..2026-10-21 and whose file names this programme (`programme:` or `programme_node.programme`), read from `research/queue/*.yaml` on main at 2026-10-21 ~18Z. Units with no programme field (486 of the 657 graded in the window) are counted in the research map, not here.

**Graded in the window: 2** (1 pass, 1 landed ungraded). Most of this programme's work is graded under the
live_strategy theme without a programme field (live_strategy graded 170 in the window: 49 pass, 33 fail, 38 indeterminate,
31 no_action_warranted, 19 open).

**What was learned**
- `trend_donchian_eth` (ETH 1h, on no roster) AS DECLARED cleared Stage 0 at power on 2022-10.. (RQ-20261018-003 PASS).
- The SOL same-symbol overlap read (RQ-20261018-001) landed 2026-10-21 and is ungraded; research-ops owns its disposition.
- Instrument-fidelity finding (Q5): ef5d-06/-07 passed ATR percentiles as 50/75/90 to flags compared against a 0-1 rank, so the
  gated arms measured only warm-up trades (ef5d-07: V50 = V75 = V90 = n 33, +5.70 R, identical). `backtest_trend.py` and
  `backtest_pullback.py` now refuse a percentile outside [0, 1]; live config already uses the 0-1 scale.

**Answered / unlocked / retired**
- Q2-C closed (470a-01, 470a-10 both FAILED their disjoint windows); Q4 closed (419b-02/-03 FAIL, -04 no_action_warranted);
  Q5 / Q7 carried by their build rows. Recorded in the tree's `questions:` map.
- P3-Q8 (breadth) authored as Stage A — five units below. P3-Q1 Stage B still waits on build row LIVE-BT-STAGE-B.

**Next 3–4 weeks (pre-registered this review)**
- RQ-20261021-7c2b-06..-10: each real-money/prop family AS DECLARED on six liquid perps no roster carries (BNB, DOGE, LINK, LTC,
  BCH, DOT), 2020-06..2026-10, pooled Stage 0 with breadth: `trend_donchian_eth_4h`, `trend_donchian_xrp_4h`, `xrp_pullback_2h`,
  `ada_pullback_2h`, `trend_donchian_eth_prop` (1h); and -13 `trend_donchian_sol_prop` (1h). A passing CELL opens Stage B (overlap read, then a re-entry case for a
  bybit_1 soak); a family that fails all six is a symbol fit.

**Cross-programme feeds**
- → P5: passing 1h cells from 7c2b-10 go to the prop EV/survival gate (P5-Q6), conditional on the firm offering the symbol.
- ← P7: the daily-bar results feed the overlap read for any daily leg added beside the 4h book.

## 1. End goal and measure

**Goal.** Every leg on a roster earns its place **at the parameters it is configured with**. A leg that drags is tuned first and retired only if tuning fails (operator, 2026-09-27: retire a line only when its registered exhaustion condition fires). A tuning result reaches a config change only after it has survived a test it was not chosen on.

**Headline measure (operator, 2026-10-14).** **Net P&L per capital-day, in R and in $, per strategy, and capital-weighted at portfolio level.** Read separately for real money, mirror, prop and paper; never pooled across classes. Mirrors carry the real-money verdicts by roster equality (`tests/test_paper_portfolio_accounts.py`).

| measure | population | instrument | baseline |
|---|---|---|---|
| **Stage-0 net R per capital-day at configured params**, per routed leg | every (account, leg) routing on a live-mode account in `config/accounts.yaml`; each leg's committed evidence record plus the `__bt.json` it names | `python3 scripts/research/stage0_capital_day_census.py --n-floor 39 --fold-share 0.75 --out <dir>` (new, this lane; weekly unit `RQ-20261014-470a-11`) | **MEASURED 2026-10-14** (table below) |
| Live net R and $ per capital-day per leg and per book | provenance-trustworthy closes, net of fee, slippage and funding | row `HEADLINE-MEASURE-CAPITAL-DAY` (build, Tier-1 read path; owned by P2's lane) | **not served yet.** Nearest number: real-money expectancy −0.3231 R lifetime (n=431, 2026-09-21, before the roster cut) |
| Stage-0 pass rate at configured params | the same routings | the census above: share graded `pulls_weight` | real money **3 of 7** legs; prop **0 of 2**; mirror 3 of 6; paper 4 of 24 |
| Tuning-result survival | every P3 sweep PASS | share of rung-S0-C confirmations that read CONFIRMED | **0 measured.** The first two confirmations are `RQ-20261014-470a-01` and `-10` |
| perf-review grade per leg | the review window | `/performance-review` | the 2026-10-10 review; read by `/perf-followup` |

**Stage-0 census, MEASURED 2026-10-14** (`stage0_capital_day_census.py`, records on `main` at this branch's base). Capital-days are position-days at 1R. Each record covers its own window, so compare signs and grades across rows, not levels.

| class | leg | grade | n | net R | R / capital-day | folds + | window |
|---|---|---|--:|--:|--:|--:|--:|
| real | `trend_donchian_eth_4h` | pulls weight | 116 | +33.33 | 0.0861 | 4/4 | 1095 d |
| real | `ada_pullback_2h` | pulls weight | 57 | +19.25 | 0.1738 | 4/4 | 365 d |
| real | `trend_donchian_xrp_4h` | pulls weight | 46 | +8.14 | 0.1266 | 3/4 | 1460 d |
| real | `xrp_pullback_2h` | **drag** (2/4 folds) | 55 | +7.23 | 0.0318 | 2/4 | 365 d |
| real | `iaum_pullback_1d` | underpowered | 7 | +7.66 | 0.0370 | 3/4 | 365 d |
| real | `slv_pullback_1d` | underpowered | 11 | +2.48 | 0.0248 | 2/4 | 365 d |
| real | `ief_pullback_1d` | underpowered | 3 | +4.32 | 0.0167 | 2/3 | 365 d |
| prop | `trend_donchian_eth_prop` | **drag** (2/4 folds) | 163 | +9.32 | 0.1062 | 2/4 | 365 d |
| prop | `trend_donchian_sol_prop` | **drag** (2/4 folds) | 65 | +5.19 | 0.0765 | 2/4 | 365 d |

Paper (`bybit_1`, `ib_paper`, `alpaca_paper`, options paper): 24 legs; 4 pull weight, 2 drag (`xrp_pullback_2h`, `mgc_trend_1h` 2/4 folds), 15 underpowered (every 1d equity and futures leg: n 3–12 on 365 days), 3 no record (`trend_donchian_1h`, `ict_scalp_mgc_15m`, `splg_trend_long_1d`). The `slv_trend_1h` figure (1.0567 R per capital-day, n=68) is about 6× any other leg's and should be checked before anyone quotes it.

**Reading.** Every real-money and prop leg is net-positive at Stage 0. Here **"drag" means fold inconsistency, not a loss**: 2 of 4 folds positive. The three alpaca 1d legs cannot be graded at all on a 365-day record. That gives P3 three priorities, in this order: (a) re-measure the underpowered real-money legs at power; (b) tune `xrp_pullback_2h`, the weakest real-money leg per capital-day and the least fold-consistent; (c) confirm before changing anything.

## 2. Standing rules for this programme

1. **Configured params only.** Every arm is built by `regime_debt_matrix.build_harness_cmd` from `config/strategies.yaml`, plus the arm's tokens (`scripts/research/exit_lever_ablation.py`). The baseline arm reproduces the committed record as a positive control wherever a record exists on the window.
2. **Full cost stack, always.** Fee, slippage and funding go through `execution_costs.resolve_cost_policy()`. Two harnesses lack it and stay out of P3's corpus until fixed: `backtest_orb.py` and `src/backtest/backtester.py` (CLAUDE.md § D1). **New this lane: `backtest_pairs.py` with `hedge_beta: rolling` mis-scales R** (§ 3 Q5), so the M22 PASSes are not read as net-of-cost evidence until `PAIRS-R-SCALE` lands.
3. **A best-of-k PASS is a lead, not a finding (rung S0-C).** A sweep picks the best of k pre-registered arms on one window, so its winning dR carries selection inflation. Before any Tier-3 proposal, it must survive **one** fresh-window confirmation:
   - the passing arm alone vs the declared leg;
   - on the disjoint window immediately preceding the one it was chosen on;
   - the same bars, nothing re-selected, and the windows not pooled.

   CONFIRMED means a Tier-3 proposal note on the owning row. NOT CONFIRMED records the lead as a selection or period artifact. Every P3 sweep unit registers this in its rule.
4. **Material, consistent, no worse drawdown.** Each comparison is graded on a materiality bar in R over the window: 1.0 R for 2h pullbacks, 2.0 R for 4h Donchian, as the 2026-10-14 entry batch used. The candidate must also have dDD ≤ 0 and win at least 3 of 4 equal calendar folds, and the baseline needs n ≥ 39. Below 39 the result is `indeterminate`, never FAIL. The try-again move is a longer window, not a looser bar.
5. **Try again with a new hypothesis, not the same parameters** (perf-followup Track 1.3). A FAIL makes the axis `honest_negative` for that leg and window. An `indeterminate` re-asks the same arms on a longer window.
6. **Nothing here edits `config/`, `src/` or a roster.** A CONFIRMED result on an off-roster leg is an input to a re-entry case under `MD-PROMOTE-S0-S1`, built as a new evidence record at the new configured params.

## 3. Questions, in dependency order

```
Q1 per-leg weight (Stage-0 census + live capital-day) ─┬─▶ Q2 tune before retire (entry axes on the drag/underpowered legs)
                                                       │        └─▶ S0-C fresh-window confirmation ─▶ Tier-3 proposal
                                                       ├─▶ Q3 power: re-measure underpowered legs on long windows
Q4 lessons (perf-followup Track 2) ────────────────────┴─▶ Q6 extrapolate (Track 3): transfer a confirmed lever to siblings
Q5 instrument integrity (pairs R scale; ORB/backtester cost stack) ─▶ M22 / new families at Stage 0
Q7 portfolio (Track 4): overlap, concentration, leave-one-out ◀── PERF-FU-LEG-REPLAY (per-trade replay, build)
P1 feeds: giveback census RQ-20261014-9807-01 is Q1's live half; exit levers stay P1's.  P2 feeds: every P3 record is a label row.
```

| Q | question | why it sits here | existing work (do not duplicate) |
|---|---|---|---|
| **Q1** | What is each routed leg's net R per capital-day, at Stage 0 and live, per account class? | Every later question picks its legs from this table | **new `RQ-20261014-470a-11`** (weekly census); live half: row `HEADLINE-MEASURE-CAPITAL-DAY`; P1's `RQ-20261014-9807-01` (giveback and live capital-day) |
| **Q2** | Does a single entry-axis change (trend floor `adx_min`, depth `pullback_frac`, breakout strength `min_confidence`, re-entry `cooldown`) beat a real-money leg as declared, and does it survive S0-C? | The cheapest lever. The 2026-10-14 entry batch (`RQ-20261014-f0e2-*`, 13 units) measured mostly legs that are **not on a roster** (`sol_pullback_2h`, `eth_pullback_2h`): the real-money legs were barely touched | f0e2-01..13 (done/queued); M21 coverage matrix (`docs/research/entry-refinement-coverage.json`, last updated 2026-07-14); `M21-REGRADE-RETEST` (row); **new `470a-02..09`** |
| **Q2-C** | Do the 2026-10-14 PASSes survive a window they were not chosen on? | Both were best-of-3 on one leg and one window | **new `470a-01`** (f0e2-05, mandatory), **`470a-10`** (f0e2-10) |
| **Q3** | Can the underpowered real-money legs (`ief`/`slv`/`iaum_pullback_1d`, n 3–11) be graded at all? | A leg that cannot be graded cannot be tuned. 1d equity history goes back decades, so the limit is the window, not the data | weekly "walk-forward re-run" units (`RQ-20261003-011`, `RQ-20261004-660`, `RQ-20261005-016`, 365 d, `research-harness-dispatch.yml`); `RQ-20261006-061` (finite TP, P1); `RQ-20260831-002` (1830 d accrual on five other 1d legs). **Proposed W2 unit:** the three alpaca_live legs on a ≥ 10-year window (yfinance `period` is uncapped for 1d) through `exit_lever_ablation.py` |
| **Q4** | What do the window's trades say the system is good and bad at? | perf-followup Track 2; lessons L1–L11 of the 2026-10-10 run | `RQ-20261010-419b-02` (pullback short side), `-03` (trend long/short asymmetry), `-04` (portfolio); rows `PERF-FU-LEG-REPLAY`, `PERF-FU-REDUCE-PNL` |
| **Q5** | Do the instruments measure what they claim, net of cost? | A PASS from a mis-scaled harness is not evidence | **new finding (MEASURED):** pairs R scale; build row **`PAIRS-R-SCALE`**; blocked unit **`RQ-20261014-470a-12`**; D1 harnesses (ORB, `backtester.py`) |
| **Q6** | Does a confirmed lever transfer to sibling legs (same family, timeframe or symbol)? | perf-followup Track 3; one pre-fixed value tested on a new leg is selection-free | **new `470a-02/03`**: f0e2-05's `adx_min=22` on the two real-money 2h pullbacks, run beside `470a-01` so the two answers read together |
| **Q7** | Which legs are the same bet twice, and which removal or addition improves window and trailing net P&L per capital-day? | perf-followup Track 4; L3: the worst 10 of 82 days carry 67 % of negative-day R on `bybit_1` | `RQ-20261010-419b-04` (blocked on `PERF-FU-LEG-REPLAY`); `RQ-20261007-017` (Stage-0 ETF baskets) |
| **Q8** | New families and small timeframes at Stage 0 (M22 small-TF, M27 scalps) | Breadth after the roster is honest | M27: `RQ-20260928-001` (HTF bias, session-bound; blocked on `ICT-SCALP-HTF`), `RQ-20261007-004` (scalp revision 0/5); prop breadth units `RQ-20261010-353c-*`, `RQ-20261011-*` (P5's pool); frontier strategy scan (weekly) |

### Q5 — the pairs R-scale finding (MEASURED this lane, 2026-10-14)

`RQ-20261007-005..008` graded the four configured M22 pairs PASS at configured params, +51.8 to +102.4 R at n 273–304. The fee-only arm sat within 0.15 R of the full stack. Two independent measurements explain why:

- **The committed ledger.** For `pairs_sol_eth` (`comms/research/RQ-20261007-005/<run>/trades.jsonl`), the mean `cost_r` is **0.0014 R per pair trade** over 304 trades, with `risk_spread` ≈ 1.34.
- **Recomputed from raw candles.** SOL and ETH 1h for May 2026 (Binance Vision), using the harness's own `_rolling_beta` (15-bar window):
  - The spread `log A − β·log B` has a 15-bar std of **1.63** when β rolls, against **0.0021** with β held at the entry bar's value. That is ~775× more risk, because β moves by σ ≈ 0.61 and multiplies log ETH ≈ 7.8.
  - The 2-leg fee plus slippage (2 × 10.5 bps) therefore costs **0.0006 R** in the harness, against **~0.50 R** at the fixed-β risk.

What this does and does not establish:

- It **establishes** that the cost-in-R term is understated by roughly three orders of magnitude for `hedge_beta: rolling`.
- It does **not** establish the sign of the honest net. Gross R is measured in the same inflated units, and the z-score entries are driven by the same β noise.
- **So the four PASSes are unreadable, not negative.**

The fix is a Tier-1 harness change (row `PAIRS-R-SCALE`). After it lands, the re-measure is pre-registered as `blocked/RQ-20261014-470a-12`. Whether the live `pairs_executor` sizes on the same quantity is a question for that row, not something established here.

## 4. Test ladders — cheap and decisive first

**Q1 — weight.**
1. **Census (weekly).** Run `470a-11`. Every real-money or prop leg graded `drag` or `underpowered` must carry an open P3 unit, or a stated "no action, because", by the next weekly pass.
2. **Two-week escalation.** A real-money leg graded `drag` on two consecutive runs with no open unit is raised to the manager as a tune-before-retire case.
3. **Live half.** Once `HEADLINE-MEASURE-CAPITAL-DAY` serves it, read the live capital-day figure beside the Stage-0 one, per class. A leg whose live sign disagrees with its Stage-0 sign over n ≥ 20 closes is a cost-fidelity question (Gate 1), not an edge question.

**Q2 — tune before retire.**
1. **Single-axis sweeps** on the real-money legs (`470a-04/05/06/07/08/09`): three fixed arms each, at the rule in § 2.4.
2. **S0-C confirmation** of any PASS: a unit authored by the reading lane with the template in § 2.3. Its window:
   - the disjoint preceding window, from public Binance Vision history back to 2018 for the crypto legs;
   - for a 1460 d record, 2018-10 to 2022-10.
3. **Tier-3 proposal** with both records, sent through the manager. The mandate resolver is checked first. A leg still on its roster changes params only through a CONFIRMED record.
4. **Expensive rung.** Pairs of axes (a 3×3 grid) only on a leg where two single axes each confirm. A grid on a leg whose single axes failed is a search, not a test.

**Q2-C — confirmations due now.** `470a-01` (`eth_pullback_2h` A22) and `470a-10` (`trend_donchian_sol_4h` VH95). Their rules:

| verdict | meaning | what follows |
|---|---|---|
| PASS | CONFIRMED | a Tier-3 proposal note (re-entry case under `MD-PROMOTE-S0-S1`; both legs are off every roster) |
| FAIL | NOT CONFIRMED | the axis is `honest_negative` on both windows |
| indeterminate | underpowered | one re-ask on the window before, nothing else changed |

**Q3 — power.**
1. **W2 unit.** The three alpaca_live 1d legs on a ≥ 10-year Yahoo window through `exit_lever_ablation.py`. One arm-free baseline plus one placebo-equal arm, so the sweep grader runs, and the rule asserts the two are identical (`--same-as`). This produces a graded record at configured params.
2. **Census rule.** A leg still at n < 39 on ten years is reported `infeasible` at Stage 0 for its timeframe. That is a roster question for the manager, not a tuning one.

**Q5 — instrument integrity.**
1. **Build** `PAIRS-R-SCALE`.
2. **Re-measure** with `470a-12`. Its rule includes a positive control: mean `cost_r` < 0.01 R means the bug is still present and the result is indeterminate.
3. **Then** decide the M22 roster from that record, not from the sprint log (M22 `next`).

**Q6 — extrapolate.** `470a-02/03` test `adx_min=22` as one pre-fixed arm on `xrp_pullback_2h` (declared 25) and `ada_pullback_2h` (declared 28). Read them together with `470a-01`:

| `470a-01` | transfers | reading |
|---|---|---|
| PASS | PASS | a family property |
| PASS | FAIL | eth-specific |
| FAIL | PASS | the transfer PASS gets its own S0-C before anything else |

**Q7 — portfolio.** Leave-one-leg-out and per-symbol de-concentration (`RQ-20261010-419b-04`) wait on `PERF-FU-LEG-REPLAY`. When it lands, the rule reads **net R per capital-day of the book**, capital-weighted, not total R.

## 5. Backlog — the next 3–4 weeks

| week | research (units) | builds (rows) | decision points |
|---|---|---|---|
| **W1** (to 2026-10-21) | **runnable now (11):** `470a-01` (confirm f0e2-05), `470a-10` (confirm f0e2-10), `470a-02/03` (A22 transfer), `470a-04/05` (pullback depth), `470a-06/07` (xrp_4h at power), `470a-08/09` (eth_4h cooldown, min_confidence), `470a-11` (census). Read `RQ-20261010-419b-01..04` as they land | `PAIRS-R-SCALE` (Tier-1 harness fix) | f0e2-05: CONFIRMED or not. Census baseline is in the brief |
| **W2** (to 10-28) | S0-C units for every W1 sweep PASS. Q3 unit for the three alpaca_live 1d legs on ≥ 10 years. `470a-12` once `PAIRS-R-SCALE` lands. Second census run | Proposal draft for any CONFIRMED real-money lever (no flip) | first Tier-3 proposal with two records, or "no lever confirmed" |
| **W3** (to 11-04) | Q2 on `trend_donchian_xrp_4h`'s remaining axes (`min_confidence`, side, `skip_hours`) if 06/07 read. Prop legs' fold inconsistency (2/4 on both): P5 picks the sizing half, P3 the entry half. Transfer of any CONFIRMED lever to the prop twins | `PERF-FU-LEG-REPLAY` (lane owned elsewhere) unblocks Q7 | M22 roster from the honest pairs record |
| **W4** (to 11-11) | Q7 leave-one-out on the replay. Census re-read: did any change move a leg's grade? (population: that leg's record after the change) | — | W5+ re-cut from the measured census |

### 5a. Machine tree, the W1 read and the audit revision (lane P3-STRATEGY-BACKLOG-1016, 2026-10-16)

The questions above are encoded in [`research/programmes/03-strategy-improvement.yaml`](../../../research/programmes/03-strategy-improvement.yaml), so `queue_replenish.py --authoring-queue` sees them.

- **W1 verdicts (closed, from `research/results/`):**
  - All entry sweeps on the real-money legs FAILED, or passed on one window and then failed confirmation.
  - **All four single-window best-of-3 PASSes failed their S0-C confirmation:** f0e2-05 → 470a-01, f0e2-10 → 470a-10, 470a-05 → RQ-20261015-4941-01, 470a-09 → RQ-20261015-4941-02.
  - Rule § 2.3 therefore changes for new work. **A new entry sweep registers its confirmation inside the unit:** 8 calendar folds over about 6 years, and a candidate must win at least 7 of 8 (the f01d style). It does not get a single-window lead followed by a separate S0-C unit. Audit: `docs/research/programmes/reviews/2026-10-16/03-STRATEGY.md` § 4.1.
  - f01d-02 (eth_prop, 8 folds) read INDETERMINATE / `control_failed`. That was ONE warm-up-boundary trade; all 163 record trades reproduced exactly. Build row `ABLATION-CONTROL-WARMUP`.
- **Runnable now: 22 units, `RQ-20261016-c56e-05..26`.**
  - **Q2, multi-fold, real money (05–09):** `ada_pullback_2h` (cooldown, `trend_lookback`), `trend_donchian_eth_4h` (`donchian`, side) and `trend_donchian_xrp_4h` (`min_confidence`).
  - **L-LADDER re-validation (10–13):** the four bybit_2 legs at Stage 0 on the disjoint window before their records.
  - **f01d-02 re-ask (14):** five years before the record, so no control is needed.
  - **Breadth (15):** `trend_donchian_sol_4h` on 2020–2023.
  - **Q3 power (16–26):** every alpaca 1d leg with a record, on about 15–18.5 years of Yahoo daily bars. GLD stands in as the power proxy for `iaum_pullback_1d`, which has identical params.
- **Withdrawn before merge (01–04):** the four `xrp_pullback_2h` single-window entry sweeps. The audit asks the operator to mark that leg's entry axes exhausted and route it to P1 exits.
- **Builds filed:**
  - `LIVE-BT-STAGE-B`: the xrp/ada live-below-backtest cause, and the mirror-vs-live close-count gap.
  - `GRADER-FAIL-WORDING`.
  - `P3-QUEUE-HYGIENE`: 10 duplicates and 12 generated units on legs with no roster, re-verified.

## 6. What this plan does not do

- It changes no config, roster, account or risk setting.
- It does not re-open the entry-time bracket ladder (answered `honest_negative` ×6 on 2026-08-10) or exit levers. Exit levers are P1's (M20/M31).
- It does not treat a paper or mirror book as evidence of edge.
- It does not quote a P&L figure from the four pairs PASSes.
- Stage-0 figures come from committed records whose windows differ. They are compared by sign and grade, never by level, until one window is re-run for all legs.

# D7 v3 partial50 keep-open action on the trend_donchian_eth_4h recipe: candidate packet (2026-11-28)

> **Doc status:** `unknown` · category `evidence` · last verified `never` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md) · lane ML-PRIMARY (session_01AFoLuKc51cceFaRxxYcwzc) · row `ML-AM-NEXT-LIVE`

**Gates this adds or changes:** none. This is a candidate packet; a lane never applies it.

## 0. Read these two first

1. **The confirming read uses the same 6,300 trades as the D8 read (f4d8-01 / f4d8-02). It is NOT independent evidence, and the two cannot be stacked.** Both grade the `trend_donchian_eth_4h` recipe's twin trades on `bp2_third60`; D8 closes the position when the neg25 head fires, D7 takes half off when the champion `holding_pays` head fires. They are two interventions on one set of trades.
2. **Power: the confirming read's MDE is about 0.035 R, above its +0.02 bar** (n_oos 6,300, conservative sd 0.99; disclosed in the unit before the run). A PASS is weak evidence and a FAIL would not have excluded a true +0.02 effect.

## 1. What the evidence says

Action: when the exit-now head fires on a `trend_donchian_eth_4h` twin trade, take **half the position off at the fire bar's close**; the rest rides the declared exit. Full cost stack (fee + slippage + funding on each arm's own hold) plus 5 bps (ESTIMATE) on the half that leaves early; the causal matched-random control is priced the same way.

| | Dev read 7d3a-01 (run 46153264435) | Confirming read 7d3a-03 (run 46172189206) |
|---|---|---|
| Population | `bp2` 60 perps | `bp2_third60` (ranks 121-180, disjoint) |
| n_oos | 11,130 | 6,300 |
| Net mean dR / trade (bar +0.02) | **+0.0222** | **+0.0255** |
| Net control q0.975 | -0.0047 | +0.0020 |
| Net folds positive | 5 of 5 | 4 of 5 |
| Head fire share | 56.7% | 57.5% |
| Verdict (registered rule) | PASS | PASS |

Sibling action `be_tighten` (stop to entry at the fire bar): **FAIL**, -0.0174, 1 of 5 folds (7d3a-02): closed on this recipe.

**Sensitivity (post-hoc, no re-grade):** 63 of the 6,300 third60 trades are `USDCUSDT` (a stablecoin pair the listing rule admitted; stop <= 0.7 bps; cost in R ~48 R each). Excluding them partial50 reads **+0.0352**, 5 of 5 folds (their mean net dR is -0.93 R). The registered number is the conservative one.

## 2. Is it a candidate? Against what?

- **The "incumbent" named in the D7 diagnosis, Labrador-1b, is TP extend-only on `ml_entry` decisions.** This packet's evidence is on a different strategy (`trend_donchian_eth_4h`). partial50 on donchian legs does not replace Labrador-1b; it would be a *new* in-trade action on a leg that has no D7 action today.
- **On the same trades the D8 close head is larger:** neg25 `close` +0.0522 net (+0.0704 ex-USDCUSDT) vs partial50 +0.0255 (+0.0352). Both are priced identically. So partial50 is the **lower-return, lower-variance alternative** to D8 `close`, not an addition to it. Applying both on one leg is not evidenced.
- The same head-serving prerequisite applies as in the D8 packet: there is no served 4h head (only `exit-head-donchian-1h-v1`, `annotate`). Tier-2 train + export first.

## 3. Recommendation

Do **not** open a separate Tier-3 for partial50 now. Fold it into the D8 decision as an *option* for the demo-floor twin (`trend_donchian_eth_4h_hd`): `close` (+0.0522) vs `partial50` (+0.0255, half the exposure kept). If the operator prefers keeping half the position, partial50 is the evidenced fallback; the live-vs-backtest read on the twin then decides. See `docs/research/d8-neg25-exit-now-tier3-packet-2026-11-28.md`.
**If no answer:** nothing changes. **Revert:** config revert of the twin leg.

## 4. Caveats

- Backtest-source twins; the 5 bps early-close charge is an ESTIMATE; no live trade has run under either action.
- partial50's cost model assumes fee and slippage total is unchanged by splitting the exit (proportional to notional) and funding is the average hold; a venue minimum-lot rule on a small position could break that.
- 7d3a-01's population (bp2) was the population cf48-04 / D8 selected on; 7d3a-03 is the disjoint read, and it is the same trades as the D8 confirming read.

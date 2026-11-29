# NinjaTrader on $100–200: which contract one stop fits, and the go-live set (2026-11-29)

> **Doc status:** `unknown` · category `evidence` · last verified `2026-11-29` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md)

> Lane `NT8-VM-BRIDGE-AND-GOLIVE-LIST`.
> - Operator 2026-11-29 ~16:28Z, relayed by Manager 29c: *"you can start trading there with as little as $50 in account … figure it out"*.
> - This memo answers that. It updates the funding section of [`nt8-golive-list-2026-11-29.md`](nt8-golive-list-2026-11-29.md) (PR #30293), which showed the MES/MGC/MHG legs cannot size at $200.
> - Tier-1 evidence. It changes no roster or config. **Gates this adds or changes: none.**

## Answer

- **One NT8 contract fits a $200 account under the existing sizer: CME Micro Ether (MET).**
- **The leg to put on it is `trend_donchian_eth_4h`.** It is already a `production` (real-money) leg on `bybit_2`:
  - Stage-0 record: +47.1R net of the full cost stack (fee 11 + slippage 3 + funding 1 bps), n = 141 OOS, 3/4 folds positive, rule D1 `pass`.
- **What MET costs per contract:**
  - One MET is about $166 notional (0.1 ETH at $1,661.63).
  - The leg's median stop is 1.80%, so one contract risks **$2.99, which is 1.5% of $200**.
  - NinjaTrader's margin for MET is $50 day-trade and $81.40 initial (overnight; ninjatrader.com margins page dated 2026-08-31). NT8's own default risk template on the laptop says $50 / $47; that is a template default, not a verified live margin. Either way a $200 account can hold one MET through the night.
- **Every other candidate is far too big at $200:**
  - Micro XRP and Micro SOL stops are 29–36% of $200, and their overnight margins ($1,527 / $1,082) exceed the account.
  - MES, MGC and MHG risk 243%+ (see the go-live list).
  - CME has no ADA contract (CLAIM).

## The numbers

**Population and sources.**
- Stops: |entry − sl| / entry from each leg's own Stage-0 evidence trade rows (`comms/strategy_evidence/runs/…`).
- Prices: CoinMarketCap, read 2026-11-29 (BTC $60,020.79, ETH $1,661.63, SOL $72.11, XRP $0.9463); gold from Kitco ($3,653 at 11:37 ET).
- Margins: [ninjatrader.com/pricing/margins](https://ninjatrader.com/pricing/margins/), page "as of 2026-08-31".
- **MET spec is MEASURED** from NT8's own instrument database on the laptop (desktop broker T057, read-only, relayed by Manager 29c 16:44Z): "CME Micro Ether Futures", 0.1 ETH per contract, tick 0.5 index pt = $0.05, USD, hours template "CME Cryptocurrency" (~Sun 17:00 CT – Fri 16:00 CT, daily break), monthly contracts `MET 12-26` (expires 2026-12-01, so the front month rolls this week), `MET 01-27`, … NT8 also lists NET (nano Ether, 0.1). The other contract sizes (Micro SOL, Micro XRP, MBT, 1OZ) are still CLAIM: cmegroup.com returned 503 on every spec page this session.

| Leg (production on `bybit_2`) | NT8 contract (unit, CLAIM) | Notional / contract | Stop % p10 / med / p90 | Stop $ / contract p10 / med / p90 | % of $200 (med) | NT8 margin day / initial | Fits $200? |
|---|---|---|---|---|---|---|---|
| `trend_donchian_eth_4h` | **MET** (0.1 ETH) | $166.16 | 1.08 / 1.80 / 2.89 | $1.79 / $2.99 / $4.80 | **1.5%** | $50 / $81.40 | **yes** |
| `trend_donchian_sol_prop` | Micro SOL, MSL on NT8 (25 SOL) | $1,802.75 | 1.83 / 3.22 / 6.28 | $33 / $58 / $113 | 29% | $50 / $1,082.40 | no |
| `trend_donchian_xrp_4h` | Micro XRP, MXP on NT8 (2,500 XRP) | $2,365.75 | 1.70 / 3.04 / 4.84 | $40 / $72 / $115 | 36% | $50 / $1,526.80 | no |
| `ada_pullback_2h` | none (no CME ADA contract, CLAIM) | — | — | — | — | — | no |
| `ml_entry` (BTC/ETH/SOL/XRP/ADA pool) | MBT (0.1 BTC) / MET … | MBT $6,002 | evidence rows carry no stop | — | — | MBT $100 / $1,884.30 | MBT no; ETH arm only via MET (stops unmeasured) |
| (`mgc_trend_1h`, not passing) | 1OZ (1 troy oz) | $3,653 | — | $14 / $49 / $193 | 24% | $50 / $247.50 | no (and not passing) |

**How the existing sizer treats `trend_donchian_eth_4h` on MET** (`risk.py`: floor(budget / stop $); under 1 contract → refused). Counted over the leg's 141 OOS signals:

| Equity | risk_pct 1% | 1.5% (`bybit_2`'s) | 2% (`alpaca_live`'s) |
|---|---|---|---|
| $200 | 21 / 141 signals size ≥ 1 | **71 / 141** (median stop just fits $3) | **113 / 141** |
| $100 | 1 / 141 | 6 / 141 | 21 / 141 |

So at $200 and 1.5–2%, half to four-fifths of the leg's signals trade one MET each, and the rest are per-trade refusals. Below $200 it mostly refuses. The operator's "$50" works for the margin (MET day margin $50), but not for the risk rule at these stop sizes.

## Go-live set (if the operator flips it; this memo flips nothing)

| Leg | NT8 contract | Stop $ / contract (med) | % of $200 | Cost per round trip |
|---|---|---|---|---|
| `trend_donchian_eth_4h` | MET | $2.99 | 1.5% | NT8 commission **$1.00–$1.60 per round trip** (MEASURED from NT8's template: $0.50 / $0.70 / $0.80 per side on the Lifetime / Monthly / Free plan; the account's plan is UNVERIFIED, asked of the operator). On top of that, CME exchange + NFA fees per micro: **CLAIM, not read**. That makes ≥ 0.33–0.53R of a median $2.99 stop before exchange fees, against 15 bps (~$0.25, ~0.08R) in the Bybit-basis evidence. The population test must carry this stack. |

## What has to be true before it goes live (facts, each filed)

1. **A real-money widening needs its own population test** (CLAUDE.md § "An account configures strategies, never symbols"). The leg's evidence is ETHUSDT perp on Bybit, 24/7. MET differs in three ways:
   - It trades CME hours, Sunday–Friday with a daily break, so weekend signals do not fire and Monday opens can gap through the stop.
   - It has basis to the perp.
   - Its fee is a fixed amount per contract, not a percentage of notional.

   A replay of the same signals on CME-hours ETH bars, with the per-contract fee, is the test. With the fee fixed per contract, ~$1 against a $3 stop is the material term. Filed as a unit under `NT8-GOLIVE-EVIDENCE`.
2. **The MET instrument must be added** to `config/instruments.yaml`: `contract_value_usd` 0.1, tick 0.5 ($0.05), and a monthly roll rule. `nt8_contract_name` must also name monthly MET contracts (`MET 12-26` expires 2026-12-01, so the roll is due this week). The resolver knows only the quarterly and metal rules today. This is a bridge change filed under `NT8-GOLIVE-EVIDENCE`.
3. **Live monitoring fact, not a gate:** on its real-money + demo book the leg is at n = 59, ΣR −0.52, lcb80 −0.18 (`comms/live_bar/latest.json`, 14:36Z). It holds production on its Stage-0 record. The live bar is the demotion watch.
4. Sim101 round trip (bridge design doc § 4) plus laptop acceptance of account 1753042.
5. Read on the laptop already: the MET spec and NT8 commissions (T057). Still open: the account's commission plan (operator) and CME exchange + NFA fees per micro.

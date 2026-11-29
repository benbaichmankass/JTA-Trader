# Tradeify: replace the breached 247 account, or switch to Perps? (2026-11-29)

> **Doc status:** `unknown` · category `evidence` · last verified `2026-11-29` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md) · lane TRADEIFY-REPLACE-247-OR-PERPS-1129 (dispatched by Manager Session 2026-11-29c; operator ask 2026-11-29 ~13:35Z, quoted in the lane brief)
>
> **Gates this adds or changes: none.** A read-only research memo. No config, src or credential touched; no account bought; every action it proposes is the operator's or a separate Tier-2/3 row.
>
> **Source tags.** **[MEASURED]** read from our own prop feed/fills API on 2026-11-29 · **[1P]** first-party Tradeify page read 2026-11-29 via WebFetch (a small-model summary of the page, so quotes are as reported; re-read the article before relying on exact wording) · **[REPO]** a recorded fact in this repo · **[3P]** third-party · **[UNV]** not verified.

<!-- population-ok: percentages here are quoted rule values or limits from the firms' rules, not measured results -->

## 0. Verdict

| # | Question | Answer | Basis |
|---|---|---|---|
| 1 | Did `tradeify_1` breach? | **YES, by our model of the rule: equity $9,391.16 is $8.84 below the $9,400 static floor.** Whether the firm has formally failed it is **not read** (the operator sees that in the app). | [MEASURED] |
| 2 | Must we switch? | **Yes in the sense that there is no choice of "buy 247 again": Tradeify 247 is closed to new purchases and `tradeify247.co` now redirects to Perps.** | [1P] ×3 |
| 3 | Should we switch to Perps? | **No. Perps forbids what we do.** "Automated trading is not available on the Platform", "There's no API for traders, and automated trading isn't available", plus a VPS/remote-access clause that also hits our VM-hosted browser driver. Using it would risk a fair-play ban and forfeiture. | [1P] |
| 4 | Will the same info work? | **No, and it is moot.** Different platform (own web app, not DXTrade), different host, no API, different rules; the login credentials, lot map, routing and executor would all be new, and the automation itself is the thing barred. | [1P], [REPO] |

**Recommendation: NEITHER. Do not buy Perps for the automated legs; retire `tradeify_1` (set it `dry_run`, Tier 2, operator-gated) and keep the prop effort on the DXTrade firms where automation is allowed (Breakout `breakout_2`, Velotrade `velotrade_1`, which already has a REST path).** Reason: the only product still on sale prohibits our execution method outright, so no amount of adapter work makes it usable; only a *manually placed* Perps account is compliant, which is a different product (§ 6, option C) and not what the operator asked for.

## 1. Did `tradeify_1` breach? (MEASURED)

**Account snapshot** (`GET /api/bot/prop/status?account_id=tradeify_1`, fed by the VM terminal read, `positions_provenance: MEASURED`, status age 0.03 h at 2026-11-29 13:38:25Z):

| Field | Value |
|---|---|
| balance = equity | **$9,391.16** (no open positions, positions_state `read`) |
| static floor (ruleset `max_drawdown_pct 0.06`, size $10,000) | **$9,400.00** |
| distance to floor | **−$8.84** (the API's own `distance_to_dd_floor_usd` is −8.84) |
| day-start balance | $9,517.46; the 3% daily limit is $300, so the daily floor is $9,217.46 and was **not** the breach (daily limit is not the trigger) |

**Independent cross-check.** Population: the 36 closed fills for `tradeify_1` in `/api/bot/prop/fills` (the API returned 148 rows; 112 are placed/open/skipped ticket states, 36 are closed). Their venue-net pnl sums to **−$608.84**, and $10,000 − $608.84 = **$9,391.16**, equal to the snapshot to the cent. So the balance is explained by the fills and the 6% floor is crossed by realized losses.

**When it crossed (reconstructed from the fills).** After the ETH short (ticket `prop-manual-90a285007e8e`, −$23.17) cumulative pnl was −$570.04 (balance $9,429.96, above the floor). The SOL short (`prop-manual-9a4d6696dcd6`, entry 70.46, SL 71.654 trailed to 71.33) was stopped out for −$38.80 at **13:22Z** (reason `sl`, exit 71.33 equals the trailed SL), taking balance to $9,391.16. Both closes carry `closed_at` 13:22Z.

**The two items the operator flagged.**
- *SOL short closed ~08:11Z* = fill 402 (ticket `prop-manual-0d65530a778a`), closed 08:08Z at 70.83, −$33.48, reason `manual`. SL was 71.171, so it was **not** a stop-out: it was a discretionary/exit-signal close (reason is inferred by the executor from exit vs SL/TP). Balance after it was about $9,453 (cumulative −$546.87), still above the floor, so it did not breach.
- *ETH "close_reason=sl, SL never reached"*: the ETH short stopped at **05:52Z** (fill 400, exit 1651.759, final SL 1651.635, the trail had moved it from 1659.587) **is consistent with an SL hit**, not suspicious. The ETH short that closed at **13:22Z** (fill 414) is the odd one: reason `manual`, exit 1647.315, SL 1652.508 (not reached), and it closed in the same minute as the SOL stop that crossed the floor. **Most likely explanation (INFERRED, not read):** the venue force-closed it when equity reached the floor (platform auto-liquidation at a max-loss breach), which also explains the "manual" label the executor assigns to any exit that is not at SL/TP. The read that settles it is the terminal's Trade History/notification for that account or the Tradeify app's account status ("failed"/"breached"); the executor log for 13:22Z would show whether we sent a close ticket.

**Caveats.** (a) The 6% static floor is **our model** of the firm's rule: the ruleset header lists max-loss-on-live-equity as UNCONFIRMED and the file is `unconfirmed: true` [REPO]; the app will show the real state. (b) Even if the firm computes the floor differently, the sum of fills is −6.09% of $10,000, which is past any 6% rule measured on balance; on a stricter intraday-equity reading the account would have been breached at or before 13:22Z, never later.

**One finding for the next account (not a cause).** The ruleset sets `per_leg_risk_usd` $10 only for the two trend legs; `ml_entry` has no entry, so it falls to `max_risk_usd: 50`. The ml_entry tickets confirm that: fill 413 risked (71.654−70.46)×41.86 = **$49.98** and fill 402 risked $49.96 (population: those two fills; fills 400 and 414 risked about $27 and $31). The operator's 11-05 baseline intent was $10/ticket. Five $50 losses on a $400 cushion is how this account ran out; a replacement account must size `ml_entry` at the same baseline or the account will repeat this. (This is a `config/prop_rulesets` edit, so a separate row; not made here.)

## 2. Can a new Tradeify 247 account be bought? **No.** [1P]

- `https://tradeify247.co` now answers **HTTP 301 → `https://www.tradeifyperps.co/`** [1P, read 2026-11-29].
- 247 FAQ (`help.tradeify247.co/en/articles/13393249`): "Purchases of new Tradeify 247 accounts have closed, so new accounts can no longer be created." "Tradeify Perps is the new brand moving forward." Existing accounts "can still trade them and request payouts under the same rules." [1P]
- Perps Terms (`tradeifyperps.co/terms`) § 1.7: "Tradeify Perps replaces Tradeify 247 for new sales", "no accounts move from Tradeify 247 to Tradeify Perps", "Existing Tradeify 247 accounts continue in their current form under their own terms and are closed to new purchases." [1P]
- Not found: any 247 "reset" or "rebuy" for a breached account (our ruleset notes none existed). **Operator check (§ 5, Q1): does the breached 247 account's dashboard still show a Reset / Retry button?** If yes it would be an existing-account product under the old rules, the only way back onto 247 DXTrade.
- Consistent with the 2026-11-23 memo (which had this as [3P] only); now first-party.

## 3. Should we switch to Perps? Comparison on what matters to our legs

Legs on `tradeify_1`: `trend_donchian_eth_4h`, `trend_donchian_sol_4h`, `ml_entry` (ETH+SOL). All are crypto, hold hours to days, and place bracketed orders (SL+TP at entry, with trail amendments).

| Dimension | Tradeify 247 (what `tradeify_1` runs) | Tradeify Perps | Effect on our legs |
|---|---|---|---|
| **Bots / automation** | "Yes, as long as you own the bot"; shared bots/signal services not allowed [1P 247 FAQ] | **A.17.1: "Automated trading is not available on the Platform"**; bots/scripts may not "place or manage trades" except the Platform's own copy-trading between your own accounts; A.17.3 company may suspend any automation. Platform guide: "There's no API for traders, and automated trading isn't available." [1P] | **Blocker.** Every leg is automated. |
| Remote access / VM | not restricted [1P not seen] | A.20: no VPS/virtual environment "where it obscures... verification of your device, network, location"; Terms § 14.2(a) same; check-ins may cover "your use of automated systems" and "a demonstration of your trading platform" [1P] | **Blocker.** Our driver runs on an OCI VM in a headless browser. |
| Consequence of violating | n/a | Fair-play violation: all accounts closed, unpaid profit and Live Fund forfeited, permanent bar, possibly across Tradeify brands [1P] | Real downside beyond the fee (and 247 is Tradeify's other brand: risk to `tradeify_1` payouts). |
| Instruments | ETH/USD, SOL/USD, XRP/USD (our lot map, [REPO]) | BTC, ETH, SOL listed ("ETH", "SOL"); ~40 assets incl. equities, indices, commodities [1P] | Fine. |
| Max loss | 6% static, per our ruleset ([REPO], unconfirmed) | **5% static**, equity incl. unrealized, "the moment your equity reaches the floor" [1P] | Tighter by 1 pt; our legs are not yet re-gated at 5%. |
| Daily loss | 3%, hard, resets 22:00 UTC [REPO] | Optional 3%; **soft** (positions closed, locked until 16:45 ET reset); or None (then leverage drops, e.g. ETH 5x instead of 10x) [1P] | Softer; compatible. |
| Leverage | BTC/ETH 5x, alts 2x [REPO] | ETH 10x / 5x, SOL 8x / 4x (with / without daily limit), total exposure ≤ 40x balance [1P] | Looser. |
| Weekend / overnight | allowed [REPO] | allowed, but **leverage and total exposure drop to 5x from Fri 16:45 ET until market reopens**; news windows also 5x [1P] | Positions above 5x get reduced; our sizing is far below that at current risk, minor. |
| Commission | 0.04%/side [REPO] | crypto 0.04%/side evaluation+funded, 0.06% live; maker=taker [1P] | Same. |
| Swap / funding | 0.033%/day flat [REPO] | crypto 0.03%/day, charged hourly, no funding rate [1P] | Same order. |
| Min hold | 20 s [REPO] | none; 50% of profit must come from trades held > 10 s [1P] | Fine. |
| Hedging | no opposing positions in same instrument [REPO] | same instrument **or any in the same Product Group**, across your own accounts too [1P] | Needs Product Group check (ETH and SOL may share one: UNV). |
| Inactivity | 30 days [REPO] | **7 consecutive days with no trade = breach** [1P] | Our 4h legs can go quiet for a week: a new risk. |
| Consistency | none on 1-Step | optional 50%, evaluation only [1P] | Choose None. |
| Fees (account) | $120 for 1-Step $10k [REPO] | 10K list $129, BETA code $78; 5K list $66 / $40 [1P] (the 11-23 memo had $117/$60; prices move) | Cheap. |
| Platform | DXTrade at `dx.tradeify247.co` | Own browser Trader Dashboard at `app.tradeifyperps.co`; "arcnine"/"ArcNine" is listed on the site among liquidity providers [1P], so it is not necessarily the platform vendor | New adapter. |
| Bracket SL/TP | works via DXTrade form [REPO] | **UNV** (platform guide does not say) | n/a once automation is barred. |

**Prior-memo claims now closed.** 11-23 asked: bots allowed? **No** (A.17.1). Weekend holds? **Yes** with a 5x cap. Max loss static? **Yes, 5%.** Commission/swap? **0.04%/side, 0.03%/day.** Platform not DXTrade? **Confirmed**, no API. (Remaining unread: "Hedging and Product Groups", "How to Trade on Tradeify Perps", the Limitless plan guide.)

## 4. Would the same info work? What carries over, what changes

Because automation is barred (§ 3), this table is the cost of doing it anyway, shown so the decision is informed, **not** a build proposal.

| Item | `tradeify_1` today [REPO] | If we targeted Perps |
|---|---|---|
| Login URL | `https://dx.tradeify247.co/` (`config/prop_platforms.yaml::tradeify_1.login_url`) | `https://app.tradeifyperps.co/` (different app) |
| Credential env var **names** | `TRADEIFY_DX_USERNAME`, `TRADEIFY_DX_PASSWORD` (values never read) | New names (e.g. `TRADEIFY_PERPS_*`); the 247 values do **not** work on the Perps app: a separate account/login created by the purchase. Operator originates values. |
| Platform adapter | `platform: dxtrade`, Playwright selectors, `ticket_opener: ask_button`, `limit_price_fill: keys`, `src/prop/platform/dxtrade.py` | **Entirely new browser adapter** (no DXTrade DOM) with its own selectors, login, order form, bracket and amend flows; no API exists to use instead. Size: comparable to the original TRADEIFY-WIRE (days of work plus drills) [estimate]. |
| Symbol / lot map | `config/prop_rulesets/tradeify_routing.yaml` (ETHUSD, SOLUSD, XRPUSD; lots 0.01 step) | New map from the Perps symbols ("ETH", "SOL") and its lot/size model: unmeasured. |
| Ruleset | `tradeify_247_1step.yaml` (6% static, 3% hard daily, 5x/2x caps, 0.04%/0.033%) | New `prop_rulesets/tradeify_perps_<size>.yaml`: 5% static, daily 3% soft or None, leverage per symbol, 0.04%/0.03%, 7-day inactivity, product-group hedging. |
| Survival gate | `comms/prop_survival/<leg>.json` under other rulesets | **Re-run** `scripts/research/prop_ev_sim.py` for each leg under the Perps ruleset (superset bar: everything a real-money leg clears plus the prop gate). The existing records (graded under `breakout_turbo_1step`, e.g. p_breach 0.934 for the ETH prop leg) must not be reused; the 11-23 break-even math (~18% pass probability needed) still applies and the one record we have is below it. |
| `accounts.yaml` entry | `tradeify_1` | New id (e.g. `tradeify_perps_1`); reusing `tradeify_1` would graft a different platform and history onto a dead account's journal. |
| Rules/guards | `src/prop/prop_rule_guards.py` keyed on the 247 ruleset | Perps guards (5% floor, 5x weekend cap, 7-day inactivity). |
| Operator-only | buy the account; originate the credential values | same, plus passing any "check-in" (device, strategy, automation use). |

## 5. What to do with `tradeify_1` now (PROPOSAL, not done)

State: `mode: live` in `config/accounts.yaml` [REPO]; the account holds no open positions and a fresh terminal snapshot is still arriving [MEASURED], so the executor is still polling a failed account and the ml_entry/trend legs will keep emitting tickets at it until its `mode` changes (or the venue rejects them). If the firm has formally failed it, the venue will reject new orders; if it has not (it may keep trading until the app marks it failed), another loss would deepen the breach, which makes **stopping new tickets** the safe move either way.

- **Proposed (Tier 2, operator OK in chat; do not run from this lane):** dispatch the `set-account-mode` system action for `tradeify_1` → `dry_run` (`docs/claude/system-actions.md` row `set-account-mode`: opens a Tier-3 hold PR, the account keeps its mode until that PR merges). Precedent: `breakout_1` was breached, set `dry_run`, then its roster cleared and `retired: true` set (config comments 2026-10-05/07/09, popup "Dead: clear its roster, retire the row"). Follow the same ladder: `dry_run` now, roster cleared and `retired: true` once the operator confirms the firm's failed state.
- Do **not** reuse `tradeify_1` as the id for a new account.
- The `ict-prop-feed@tradeify_1` unit and executor then idle; an `is_retired_account` skip silences the hourly alarm (as for `breakout_1`).

## 6. Recommendation and options

**Recommendation: neither (do not buy 247, do not buy Perps for automation).** Reasoning: 247 cannot be bought; Perps bans the method; the economics of the one product left would also be marginal even if allowed (our prop book's p_breach is high, § 4). The compliance and ban risk is a cost beyond the account fee, and extends to the Tradeify account family.

Operator decisions (choose one each):

1. **What happens to `tradeify_1`?**
   A. `dry_run` now, retire the row after the app shows "failed" (Recommended). B. Retire the row at once (roster cleared + `retired: true`). C. Leave live until the app shows "failed" (not recommended: tickets keep firing at a dead account).
2. **Where does the prop effort go?**
   A. Concentrate on the DXTrade firms that allow ownership-bots, `breakout_2` and `velotrade_1` (REST path already built) (Recommended). B. Open one more account at a DXTrade firm that is still selling (a separate scoping lane). C. Stop prop expansion.
3. **Perps at all?**
   A. No (Recommended). B. Only as a manually placed account, fed by our signals/Telegram tickets with no browser or VM automation: compliant but labour-heavy, needs its own EV case, and "copy trading between your own accounts" is the only allowed mechanization. C. Ask Tradeify support whether a private automated-trading arrangement exists (low odds; the rules say no).
4. **Does the 247 dashboard still offer a reset?** (see questions below; a "yes" reopens the 247 route.)

**Questions the operator can answer in the app in a few minutes**

1. On the breached 247 account, does the dashboard show **Failed / Breached**, and is there a **Reset / Retry / Buy again** button, and what does it cost?
2. In the 247 account's trade history around **13:22Z today**, is the ETH short closed at 1647.315 labelled as a **liquidation / breach close** by the platform, or did you or an automation close it?
3. On `app.tradeifyperps.co` Trader Dashboard (and "How to Trade on Tradeify Perps"): can a stop-loss and take-profit be attached at order entry? (Only relevant if option 3B is picked.)
4. Is ETH and SOL in the **same Product Group** ("Hedging and Product Groups" article)? (Same condition.)
5. Any message from Tradeify about the account (email, in-app notice) stating the breach reason?

## 7. Change list (if the recommendation is taken)

| # | Change | Tier | Who |
|---|---|---|---|
| 1 | `set-account-mode` `tradeify_1` → `dry_run` | 2 (action) / 3 (config PR, hold) | operator OK, then a session |
| 2 | After the app confirms "failed": clear `tradeify_1` roster, `retired: true`, mark checklist/legs accordingly | 3 | operator-approved PR |
| 3 | For any **future** prop account: add `ml_entry` to `per_leg_risk_usd` so it sizes at the baseline, not $50 | 3 (ruleset) | separate row |
| 4 | No Perps adapter, ruleset or survival run | n/a | not proposed |

## Sources (read 2026-11-29)

- `https://tradeify247.co` → 301 → `https://www.tradeifyperps.co/` (home: 5K/10K/25K/50K, 5% static, optional soft 3% daily, up to 40x, "Trade 40 assets", no automation statement). [1P]
- Perps Terms of Use `https://www.tradeifyperps.co/terms` §§ 1.7, 14.2, 5.3, 2.27, 32.2. [1P]
- Perps help centre `https://help.tradeifyperps.co`: [Trading rules](https://help.tradeifyperps.co/en/articles/18320071-trading-rules) (A.8-A.25), [Loss limits](https://help.tradeifyperps.co/en/articles/18320039-loss-limits-and-the-trading-day), [Commissions and swap](https://help.tradeifyperps.co/en/articles/18320341-commissions-and-swap), [Markets and leverage](https://help.tradeifyperps.co/en/articles/18320161-markets-and-leverage), [Platform guide](https://help.tradeifyperps.co/en/articles/18320374-platform-guide), [Trader check-ins](https://help.tradeifyperps.co/en/articles/18334003-trader-check-ins-and-fair-play). [1P]
- 247 help centre FAQ `https://help.tradeify247.co/en/articles/13393249-tradeify-247-faq`. [1P]
- Third-party search summary on Perps weekend holds / bots (conflicting, not relied on): propfirmcircle, thepropfirmguide, propvator. [3P]
- Our data: `GET /api/bot/prop/status?account_id=tradeify_1`, `GET /api/bot/prop/fills?account_id=tradeify_1&limit=300` (2026-11-29 ~13:38-13:45Z); `config/accounts.yaml`, `config/prop_platforms.yaml`, `config/prop_rulesets/tradeify_247_1step.yaml`, `tradeify_routing.yaml`; `docs/research/tradeify-perps-scoping-2026-11-23.md`.

# Desk macro daily brief: the 13:00Z routine prompt (proposed, for the manager's trigger)

> **Doc status:** `unknown` · category `evidence` · last verified `never` · registered in [`docs/DOCUMENT-INDEX.md`](../../DOCUMENT-INDEX.md) · **nobody has verified this document's status — do not act on it as current**

The manager pastes the block below into the 13:00Z trigger. `.claude/skills/trading-desk/SKILL.md` § 7b is the binding text and wins on any conflict.

```
DESK-MACRO-DAILY lane (advice-only, Tier 1). Read .claude/skills/trading-desk/SKILL.md section 7b and follow it in order.

The brief exists to PROPOSE TRADES from a WIDE input set. Operator, 2026-11-26, verbatim: "It needs to have very wide variety
of inputs, all the information that it needs in order to propose trades, and it needs to be proposing trades. That's what we
built here."

1. Grade the record: python3 scripts/ops/desk_macro_outcomes.py, then --summary. Calibrate today's judge_prior values on it.
2. Build the packet: python3 scripts/ops/desk_macro_packet.py --check (dry run, writes nothing: a broken source shows here),
   then python3 scripts/ops/desk_macro_packet.py (writes comms/desk/macro/packets/<stamp>.json). Read ALL of it:
   prices/ATR/levels for every rostered symbol (the panel), the screen (movers, unusual range), tradability, the calendar (note n_with_consensus and every schedule_unconfirmed row: re-check
   the date of any such row before using it), event-study priors, COT, valuation, crypto OI, roster legs and the desk book,
   prior outcomes. A part that is stale or could_not_look is evidence you lacked; say so in the brief's notes. Never treat it as
   an empty reading.
3. ANALYSE: the brief is an analyst, not an aggregator. Operator 2026-11-26, verbatim: "It should be looking at data to develop
   its own forecasts ... Not just aggregating open source data, but actually making inferences of deep big data analysis."
   Run python3 scripts/ops/desk_macro_analysis.py --packet <packet>: release nowcasts (own point + 80% interval + model vs naive
   RMSE) and the whole-panel relative-value screen. Go deeper in Python where a question calls for it (scripts/macro/ event-study,
   COT/valuation horizon-IC, sysdyn tools). Name every data gap in the brief's notes.
4. Search wide, Bigdata.com and the open web, one focus per call: every high-impact event in the next 14 days and its consensus;
   Fed pricing and speakers; rates and the dollar; equity-index drivers; gold and copper drivers; crypto flows (ETF flows,
   stablecoin supply, funding, liquidations, regulation); geopolitics and policy; plus at least one search per desk symbol.
   Every item you use becomes a sources[] entry (retrieved_at <= judged_at, content_sha256).
   The universe is ANY symbol we can trade (operator 2026-11-26: "it shouldn't be limited to any specific symbols ... if it
   has the data to support it"). For any symbol outside the panel you want to propose, run
   python3 scripts/ops/desk_macro_packet.py fetch --packet <packet> SYM [SYM ...] and list the file in fetch_paths. The writer
   refuses a symbol with no measured bars or no tradability answer for its venue_class.
5. Draft trades, always: rank candidates across every symbol you hold data for by expected net R, using the packet's ATR levels and the
   searched catalysts. List the best 3-5, each with entry/stop/TP (a real predictive TP inside the venue cap, no size),
   tp.p_hit, judge_prior, catalyst, invalidation and cited sources. On a thesis-free day, still list them; a low judge_prior is
   the honest record. The writer refuses trades == [] unless the packet's prices part is could_not_look.
   Every trade carries a `management` block for the live-trade-review sessions (operator 2026-11-26): design, expected_path,
   watch_for[] ({signal, source_ids, check?}), catalyst_timing[], tighten_if[], exit_early_if[], do_not[],
   thesis_invalidated_by. Give an item a machine check {kind: close_above|close_below|high_above|low_below, level} wherever
   it is a price level; the outcomes replay grades those.
   Run python3 scripts/ops/desk_macro_analysis.py --packet <packet> --candidates CANDS.json for each candidate's empirical
   TP-before-SL rate on its own history; set tp.p_hit / judge_prior from it.
   forecasts[] is required: copy each analysis brief_forecast and SOURCE ITS CONSENSUS in-run (Bigdata.com / web, cited):
   consensus_read_state measured + consensus_source + gap_z, or could_not_look + consensus_reason. The own-vs-consensus gap
   is the primary trade signal (operator 2026-11-26: "The best edge that we can get from this is when we think we know
   better than what the consensus is."). Add any own asset
   forecasts, and list each trade's forecast_ids.
   Each trade also carries a `review` block (taxonomy; design docs/research/macro-brief-to-execution-2026-11-29.md s2):
   entry_conditions[] (the conditions that justify the entry, each {signal, source_ids?, check?}; the live reviewer re-checks
   them on the review baseline), expected_bars {lo, hi} from your analysis (hi <= good_till_bars + horizon_bars), and
   baseline_timeframe only to make it COARSER than the class default (tactical 1-3 bars: 4h; swing 4-10: 1d; position 11+: 1d).
5b. CHECK EACH TRADE AGAINST WHAT EVERY ACCOUNT CAN TRADE (operator 2026-12-01: "the macro desk is trading on all the
   accounts, on all the symbols that we have available trading ... it can look for the trades that it thinks are good and then
   check them against the list to see if they exist and what we can trade, and if not, then what we might have instead").
   Ideas first, then the check, per trade: (a) list every account whose config/accounts.yaml `strategies:` carries
   claude_desk_macro or claude_desk (all live books, prop included); (b) for each, is the symbol tradable there? crypto
   perps: bybit_* = the packet's tradability row; PROP accounts (exchange breakout) only fill what their venue maps --
   config/prop_rulesets/<routing>.yaml `symbols:` AND config/prop_platforms.yaml `enabled_venue_symbols` (dxtrade accounts) or
   `phone_accounts.<acct>.instruments` (breakout_2); ETFs/equities = alpaca/ib tradability row; (c) where it is NOT
   tradable, name the closest tradable proxy on that account (e.g. IAUM for GLD on a small Alpaca book, ETHUSDT for a BTC
   view on a prop book only if the thesis holds for it) or say "skip <account>". State per trade, in its notes, which
   accounts will carry it and which skip and why. Never invent a mapping the config does not carry.
6. Set packet_path, packet_sha, fetch_paths and analysis_paths in the brief. Then run: python3 scripts/ops/desk_macro_write.py validate BRIEF.json, then
   write BRIEF.json (stamp judged_at from `date -u`: the writer refuses a judged_at more than 120 s ahead of the clock). Commit the packet,
   every fetch and analysis file, the brief JSON and its .md render together (Tier 1). A lane cannot push to main (branch protection:
   required check "guards"), so land them by PR: branch lane/<slug>; python3 scripts/ops/claim_merge_slot.py --branch-claim
   --branch <branch> --held-by <session>; commit .github/merge-slots/<slug>.json, .github/pr-landing/<slug>.json (tier 1, landing
   self) and .github/pr-automerge-requests/<slug>.txt with the data; push, open the PR, enable auto-merge (squash; the merge guard
   wants `touch /tmp/.claude-merge-claim-<session>-<pr>` first). Report to the manager: the trade list, n sources, and every part
   whose read_state was not measured.
7. The operator's email (row MACRO-BRIEF-TO-EXECUTION; operator 2026-11-29: "I want to get the macro brief as an email ...
   including any decisions needed from me"). Run:
   python3 scripts/ops/desk_macro_decisions.py email comms/desk/macro/<day>.json --out comms/desk/macro/<day>.email.md
   and commit the .email.md beside the brief (it is the logged copy; add it to the same PR if the PR is already open). Send it with the Gmail connector (send_message) to the
   operator's own inbox (the account's own address, from your session context; never write an address in the repo): subject =
   the file's first line after "Subject: ", body = the rest. If you have no Gmail connector, report the path and the manager sends it.
   Real money is offered only for symbols on the claude_desk_macro list in config/strategies.yaml (read by the tool); every other trade is
   paper_only and carries no question. The doc_id is brief-specific (macro-<brief stamp>).
   If the email lists any decision, also print the console entry:
   python3 scripts/ops/desk_macro_decisions.py console-doc comms/desk/macro/<day>.json --url <decision doc url or the console url>
   and put it in your report; the manager posts it (ArtifactData set on the console, collection decisions).
   HOW THE OPERATOR ANSWERS (MACRO-APPROVAL-DIRECT-PATH, operator 2026-11-29: "We cannot be merging a PR for every one of
   those trade decisions"): once the brief lands, the VM's desk_intake sends ONE Telegram Approve / Reject message per
   real-money trade and lists it on the SPA approvals page; a tap there executes, with no commit and no PR. An answer that
   arrives by email, on the console doc or in chat is relayed by the manager with
   python3 scripts/ops/desk_macro_decisions.py answer comms/desk/macro/<day>.json --trade T<n> --decision approve|reject \
       --channel email|console|chat --quote "<verbatim>"
   which POSTs the ops channel's macro-approval action (POST /api/bot/ops/actions -> trade_approvals.decide). Never record
   an answer in comms/desk/macro/approvals.jsonl and never open a PR for one.

Constraints: never place, size or amend an order, and never write config/ (paper routing of the brief's trades is the VM's
desk_intake --macro, not yours). Use the model tier (opus-tier) in the
brief, never a model id. No secrets and no balances.
```

# Manager handoff: Manager Session 2026-12-05b -> next

Written 2026-12-05 ~19:58Z by session_01AFoLuMa7F8vNkGfqxZxrLG (context 781.5k = 78%, past the 650k rotation point). am:OPS (session_01AFoLuMS4Z9TpQ8GuF6vj7B) creates the successor and rewires the 7 triggers bound to 12-05b.

## Capacity / pace
- Operator Settings > Usage reading ~19:55Z 12-05: weekly 66% (63% at 14:40Z); app still warns run-out Monday morning; reset Wed 12-09 ~18:00Z.
- PACE (operator 14:44Z): approved builds are now ALL landed. Desk + slow ML only until the reset. Start nothing new. Stay lean: batch, targeted reads only.

## Live lanes
| Lane | Session | State |
|---|---|---|
| DESK-OPS-W49 (Opus) | session_01AFoLuL7TqaTkeSTL4pq2Ya | Forward real-money/prop LTR + desk wakes from ops-flags #31148. NEW 18:40Z: DESK-OPS polls the live-review due list itself on every self-wake for ALL accounts incl. paper (paper wakes never reach #31148). |
| ML-PRIMARY (Sonnet) | session_01AFoLuHrhXm2523jDM9k4Pm | Queue empty, slow ML only. Scheduled: 20:15Z velotrade capped-TP check, 20:20Z real-money SL/TP close observation, Mon 12-07 15:30Z Alpaca sizing. Its exec POSTs are refused: manager runs ops execs. |
| am:DESKTOP broker | session_01AFoLuMN1yNmBJpYxyBL5D5 | T108 acked (reports to 12-05b). Next id T109: post one naming the successor. |
| am:OPS | session_01AFoLuMS4Z9TpQ8GuF6vj7B | creates successor |

## Merged today by 12-05b (all CI green, squash, manager-merged)
#31869 (LTR-BANK-R-POLICY unit), #31871 (config-sync audit), #31875 (priced menu), #31876 (option-grid timer), #31879 (decision dataset), #31883 (single-pass audit), #31873 (config-sync timer), #31905 (one-walk graft check). Also 12-05a merged #31852/#31864/#31868 at 14:44Z.
- OBSERVED live: #31863 thin-window pricing, #31864 chart_ltf, #31868 partial pricing, #31875 menu (16:04Z/17:26Z packets), #31857 cooldown exemption. ict-ltr-option-grid.service manual run 17:23Z: ok, dataset 969 rows. First scheduled tick Sun 05:41Z closes LTR-DATA-AT-OPEN / LTR-DECISION-DATASET (landed_unproven).
- velotrade TP fix #31840: TP/SL = package on 3 fills; capped (>9.9%) case still unobserved (PROP-VELOTRADE-TP-MISMATCH landed_unproven).

## Config sync (CONFIG-SOURCE-OF-TRUTH) — PARKED until after 12-09
- ict-config-sync-audit.timer is DISABLED on the VM (OPS-20261205T182239Z-exec-6acb13). Revert: sudo systemctl enable --now ict-config-sync-audit.timer.
- Why: the full run still exceeds 300 s on the 2-core live VM (graft walk 54.7 s OK, but `git log -p` per file 20-60 s cold lazy-fetch + CPU starvation). No rows written.
- Operator requirement 15:39Z (verbatim on the row): the sync must run on our own scripts/bots, never a Claude routine; big builds wait for after the reset. The automated back-port PR opener is filed for after the reset.
- VM checkout was unshallowed at 16:28Z; .git/shallow regains grafts from live_review_packet.py's depth-1 desk/decisions fetch (harmless now; left as is).
- After-reset plan on the row: run the audit off the live VM (trainer VM or GitHub Action on a full clone), one `git log -p` over all overlay files.

## Open real-money / prop positions (~19:50Z)
- bybit_2 ETH short runner pkg-e2784b: SL breakeven 1413.84, TP measured-move (moves every ~5 min, ~1185); held.
- bybit_2 XRP short pkg-3d4d: SL 0.7935 / TP 0.6621; held.
- bybit_2 ml_entry longs (opened 16:03Z): ADA pkg-26f58 SL breakeven 0.116; SOL pkg-feeea SL 54.08, 50% closed 19:28Z; BTC pkg-b02c SL 42,255 (breakeven).
- alpaca_live XLU 3 sh: SL 43.8 / TP 45.9 (weekend).
- velotrade_1: SOL 3.1 (SL 54.08), XRP 20 (SL 0.7096), BTC 0.017 (SL 42,255): all stops >= entry. Cushion $77.55 on equity; ~+$53 above the $4,650 floor if all SLs hit (operator asked 17:30Z for a conservative buffer-building pass; done 17:46Z + 19:28Z).

## Rows filed/updated by 12-05b
RESTART-ALERT-PROP-COUNT, LTR-PACKET-HEALTH-NO-TICKET-DEGRADED (new, queued after reset); PROP-VELOTRADE-SL-AMEND-SHORT (dropped, dup of DESK-OPS's PROP-VELOTRADE-SL-AMEND-LEVEL-DRIFT, now re-scoped to amend latency/no read-back); CONFIG-SOURCE-OF-TRUTH, PROP-VELOTRADE-TP-MISMATCH, LIVE-VM-CPU-SATURATION-1112 (18:23Z measurement: 2 cores, load ~9, CPU pressure ~70%, git-sync 1.5-3 min CPU per 5-min run), DESK-OPS-W49 (paper-LTR routing).

## Known noise / don't chase now
- ib_paper DOWN + MGC MONITOR BLIND: weekend IB gateway; paper only. Re-check Sunday night when futures reopen.
- Backup-poster duplicate LTR wakes / evidence_conflict: forward once.
- Each ops exec pings the operator: keep execs minimal.

## Lessons
- Run a probe before a fix: two PRs (#31883, first #31905) targeted the wrong cause; one 30 s read-only probe settled it.
- A long-running exec piped through `| tail` loses all output on timeout; log to a file or avoid tail.
- git archive on the blob-filtered VM clone lazy-fetches everything: don't.

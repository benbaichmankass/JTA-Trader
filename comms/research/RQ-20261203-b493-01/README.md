# RQ-20261203-b493-01 — tlt_pullback_1h Stage-0 after the pullback harness gap-fill fix

**Result: RULE-D1 FAIL.** net_r_oos **-3.1437** (n_trades_oos 75, 4 time-folds, 3 of 4 positive) vs the committed record's **+8.1699** (n 75).
Fee-only net R 16.7626 -> 5.4463. Record `evidence/tlt_pullback_1h.json` (faithful, read_state measured); workflow run 47159445557.

- **Rule (registered before the run, unit RQ-20261203-b493-01):** RULE-TLT1H-GAPFILL-20261203 = RULE-D1, net_r_oos > 0 net of the full cost stack (fee 0 + slippage 5 bps round trip + funding 0); FAIL otherwise; INDETERMINATE below n 10 or if not faithful.
- **Config:** the operator-approved real-money config: side_filter long, tp_r 3.5, tp_intent r_multiple (RQ-20261112-5ab1-01 k*=3.5R), forming decision bar, us_equity_intraday session. Same corpus and window as the committed record (Alpaca iex 1Hour + 1Min, 2025-06-02 15:00 .. 2026-11-11 20:00, `--end 2026-11-13`).
- **What changed:** only the harness's exit-fill rule (PR 31261): a stop/target touched on a bar that OPENS beyond it now fills at the OPEN (as live and scripts/backtest_trend.py do) instead of at the stop price.
- **Isolation (`isolation_per_trade.json`):** the same 75 entries in both runs (0 added, 0 removed); 31 of 75 trades change net R, summing +1.96R (old fill) -> -9.35R (open fill); the whole -11.3R swing is the exit-fill rule. Fold net R: +1.0633 / -9.1159 / +1.6522 / +3.2567 (committed: +5.3741 / -5.8583 / ...).
- **Caveats:** RULE-D1 is a pooled sign test, not a significance test (committed record: t 0.72 on the old number). The 5 bps slippage is the committed record's. The committed comparison record is comms/research/RQ-20261114-db1a-14/43620924535 (on main).
- **Not decided here:** the demotion of the leg is the manager's (Tier 3); this lane touched no roster.

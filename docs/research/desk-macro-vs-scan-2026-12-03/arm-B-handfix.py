#!/usr/bin/env python3
"""One-off hand-fix of DP-20261203T1901Z-scan-1h for lane DESK-MACRO-VS-SCAN-TEST arm B. Records every change."""
import json, sys, copy, hashlib
from datetime import datetime, timezone
sys.path[:0] = ['/home/user/JTA-Trader/scripts/ops', '/home/user/JTA-Trader/scripts', '/home/user/JTA-Trader']
import desk_scan_packet as dsp

W = '/tmp/claude-0/s/185351064583/scratchpad/w/'
P = json.load(open(W + 'packet_orig.json'))
H = copy.deepcopy(P)
changes = []

# (a) near-signals
near = json.load(open(W + 'near_items.json'))
ml_rows = [json.loads(l) for l in json.load(open(W + 'log_ml_decision_shadow.json'))['lines']]
latest = {}
for r in ml_rows:
    if r['bar_close'] <= '2026-12-03T19:01:00+00:00':
        latest[(r['strategy'], r['symbol'])] = r
syms = {u['symbol'] for u in P['universe']}
ml_near = []
for (strat, sym), r in sorted(latest.items()):
    if sym in syms and r.get('side_at_tau') in ('long', 'short') and r.get('traded_symbol'):
        ml_near.append({"order_package_id": None, "leg": strat, "symbol": sym, "side": r['side_at_tau'], "timeframe": "1h",
                        "status": "near_signal", "bars_to_signal": 1, "entry": None, "sl": None, "tp": None,
                        "hand_fill_source": f"ml_decision_shadow.jsonl bar_close {r['bar_close']}: pred_{r['side_at_tau']}="
                                            f"{r['pred_long'] if r['side_at_tau']=='long' else r['pred_short']} > tau {round(r['tau'],4)}; "
                                            f"trading_bar=false (fires at the next decision bar if it holds)"})
H['system_book']['items'] = (P['system_book']['items'] or []) + near['items'] + ml_near
H['system_book']['near_signals_read_state'] = 'partial_read_hand_fill'
H['system_book']['near_signals_hand_fill'] = {
    "looked": near['looked'] + [f"{i['leg']}/{i['symbol']}/1h (ml_decision_shadow)" for i in ml_near],
    "denominator": f"{len(near['looked'])} unit legs (desk_near_signals.py run locally at cutoff 19:01Z, its withheld items recovered) "
                   f"+ {len(ml_near)} ml_entry/ml_entry_v2 leg x symbol from the served decision log, of 272 rostered leg x symbol",
    "not_looked": "all ml_entry_eq / ml_entry_eq_struct / index_capitulation_1x legs (no unit the probe knows, no served score route), "
                  "every *_1d equity/futures leg (probe has no 1d candles), e4_oi_shock_1h (no unit), the 5m/15m ICT scalps",
    "novelty_rule_for_this_test": "a found near-signal -> duplicates_near_signal; otherwise unverifiable (partial read is NOT a read)"}
changes.append({"block": "system_book", "change": f"added {len(near['items'])} near-signal items recovered from desk_near_signals.py "
                "(the producer computes them but withholds all items unless every one of 272 legs is looked) and "
                f"{len(ml_near)} ml_entry/ml_entry_v2 near-signals from /api/diag/log_file?name=ml_decision_shadow; "
                "near_signals_read_state could_not_look -> partial_read_hand_fill (a value the schema does not have)"})

# (b) ml[]
mon = json.loads(json.load(open(W + 'mon.json'))['lines'][0])
fresh = mon.get('__model_freshness__', {})
ml = []
for (strat, sym), r in sorted(latest.items()):
    if sym not in syms:
        continue
    ml.append({"model_id": r['model_id'], "strategy": strat, "symbol": sym, "bar_close": r['bar_close'],
               "pred_long": r['pred_long'], "pred_short": r['pred_short'], "tau": round(r['tau'], 6),
               "side_at_tau": r['side_at_tau'], "trading_bar": r['trading_bar'], "traded_symbol": r['traded_symbol'],
               "cost_r_est": r.get('cost_r_est'),
               "unit": "predicted net R at the artifact bracket (R = sl_atr x ATR14, default 2 x ATR; horizon = artifact horizon_h, default 24h); src/units/strategies/ml_entry.py",
               "read_state": r['read_state']})
H['ml'] = ml
H['ml_context'] = {
    "ml-decision-entry-v1": {"freshness": {k: fresh.get(k) for k in ('data_through', 'age_days', 'grade')},
                             "live_monitor": {a: (mon[a].get('evaluated') or {}) | {"population": mon[a].get('population')}
                                              for a in ('bybit_2', 'bybit_portfolio') if a in mon}},
    "ml-decision-entry-v2": "no live monitor row read for v2 in ml_entry_live_monitor_state (UNVERIFIED live record)",
    "not_filled": "ml_entry_eq (equity pool) scores: /api/diag/ml_pool_snapshots exposes the FEATURE pool (bar 20261203T1600Z, 168/173 covered), not scores; "
                  "re-scoring needs the served artifact (not attempted). Regime/exit heads in /api/bot/shadow/predictions carry no symbol key and are not entry predictions."}
changes.append({"block": "ml", "change": f"[] -> {len(ml)} served ml_entry (v1) / ml_entry_v2 (v2) predictions for the 6 crypto symbols at bar_close 19:00Z, "
                "plus ml_context (v1 stale 437 d; live on bybit_2 n=103 mean -0.31 R se 0.10, flags ENTRY_LIVE_NEGATIVE)"})

# (c) longer horizons
cand = json.load(open(W + 'candles_4h_1d.json'))
HZ = {'4h': (3, 6, 12, 18, 30), '1d': (1, 2, 3, 5)}
extra, uni_htf = [], {}
for key, bars in cand.items():
    sym, tf = key.split('|')
    if len(bars) < 60:
        continue
    extra += dsp.base_rates(sym, tf, bars, HZ[tf], lookback=3000)
    atr = dsp.atr_series(bars)[-1]
    uni_htf.setdefault(sym, {})[tf] = {"last_close": bars[-1]['close'], "atr14": dsp._r6(atr) if atr else None, "bars": len(bars),
                                       "first_bar": datetime.fromtimestamp(bars[0]['time'], timezone.utc).date().isoformat(),
                                       "htf_trend": dsp.htf_trend(bars)}
H['history']['rows'] = P['history']['rows'] + extra
H['history']['hand_fill_htf'] = {"timeframes": {k: list(v) for k, v in HZ.items()},
                                 "method": "desk_scan_packet.base_rates (same forward-R, same execution_costs cost stack incl. funding over hold_hours) on 4h/1d candles from /api/bot/candles limit=1000, closed before 19:01Z",
                                 "r_unit": "ATR14 of THAT timeframe at entry", "n_note": "1d n is per-symbol small (crypto ~990, equities ~ <=1000 sessions); windows overlap: effective n ~ n / horizon"}
H['universe_htf'] = uni_htf
changes.append({"block": "history", "change": f"+{len(extra)} rows on 4h (h 3/6/12/18/30 = 12h..5d) and 1d (h 1/2/3/5 days) bars, plus universe_htf (last_close, ATR14, htf_trend per tf)"})

H['meta']['hand_fixed'] = {"by": "lane DESK-MACRO-VS-SCAN-TEST arm B", "at": datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                           "base_packet": P['meta']['packet_id'], "changes": changes}
H['meta']['missing_inputs'] = [m for m in P['meta']['missing_inputs'] if not m.startswith('ml:')] + \
    ["ml (partial): ml_entry_eq equity scores not filled (features only)"]
json.dump(H, open(W + 'packet_handfixed.json', 'w'), indent=1, sort_keys=True)
json.dump(changes, open(W + 'changes.json', 'w'), indent=1)
print(json.dumps(changes, indent=1)); print('extra rows', len(extra))

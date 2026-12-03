# NT8-E2E-LIVE-ROUNDTRIP exec script (2026-12-03)

Written by lane NT8-VM-BALANCE-READER for Manager Session 2026-12-02c, to be submitted as ONE ops exec (one operator
tap). This lane does not run it. Row NT8-E2E-LIVE-ROUNDTRIP; runbook `docs/runbooks/nt8-e2e-live-roundtrip-2026-12-02.md`.

- `nt8_e2e_roundtrip.py` — sha256 `842fcb998fa2e90cd9fb56c60641f596c84c721242919ef2e9598387e4948187`. Run on the VM from
  the repo root: `cd /home/ubuntu/ict-trading-bot && .venv/bin/python <path>/nt8_e2e_roundtrip.py`. One JSON line on
  stdout; exit 0 done+flat, 2 aborted before any order, 3 aborted after entry (flattened), 4 flat NOT confirmed (act now).
- `test_nt8_e2e_roundtrip.py` — 19 tests against the REAL `BridgeStore` (temp DB) with a simulated laptop that
  pulls `pending_requests` and posts `record_results`. Run from a checkout at the deployed sha:
  `python3 -m pytest -q docs/records/2026-12-03-nt8-e2e-roundtrip/test_nt8_e2e_roundtrip.py`.

Relies on: `BridgeStore.status / needs_attention / enqueue_bracket / read_back / enqueue_change / enqueue_cancel /
enqueue_close` (src/units/accounts/nt8/bridge_store.py), `nt8_contract_name` (src/units/accounts/nt8/client.py), and
`GET http://127.0.0.1:8001/api/bot/candles?symbol=MES&interval=5m` (src/web/api/routers/candles.py, the web API's IB path).
That feed measured ~15 min delayed on 2026-12-03, so the bracket is enqueued wide (L±10) and moved to fill∓4 after the fill.

## v2 (2026-12-03 ~09:00Z), after attempt 2

Attempt 2 (08:28Z, OPS-20261203T082753Z-exec-ee2cf2): entry, both legs WORKING (STOPMARKET fix confirmed live) and
the flatten all PASSED; the bracket amend FAILED on the read-back only. NT8 applied the CHANGE in 3 s (broker watcher
08:28:52Z), but the v1 script polled every 5 s with `while clock() < deadline`, so with a 10 s window it read only at
+0 s and +5 s and never at the deadline. A read-back arriving just after +5 s (bridge poll, then exec, then the next bridge POST; measured at
<=5 s in attempt 3) was missed. v2 reads every 1 s in the short phases (5 s in the hold), always does a final read
at/after each deadline, and allows 30 s for the change read-back. `NT8_E2E_ACCOUNT=Sim101` runs the same path on the
paper account first (ids `NTSIM1-<HHMM>`). v1 (sha df9310...b3bf) fails the new regression test; v2 passes.

# NT8-E2E-LIVE-ROUNDTRIP exec script (2026-12-03)

Written by lane NT8-VM-BALANCE-READER for Manager Session 2026-12-02c, to be submitted as ONE ops exec (one operator
tap). This lane does not run it. Row NT8-E2E-LIVE-ROUNDTRIP; runbook `docs/runbooks/nt8-e2e-live-roundtrip-2026-12-02.md`.

- `nt8_e2e_roundtrip.py` — sha256 `df93101235ecdf1c6829387ca65507f045a82df65010bdded3aca9852960b3bf`. Run on the VM from
  the repo root: `cd /home/ubuntu/ict-trading-bot && .venv/bin/python <path>/nt8_e2e_roundtrip.py`. One JSON line on
  stdout; exit 0 done+flat, 2 aborted before any order, 3 aborted after entry (flattened), 4 flat NOT confirmed (act now).
- `test_nt8_e2e_roundtrip.py` — 15 tests against the REAL `BridgeStore` (temp DB) with a simulated laptop that
  pulls `pending_requests` and posts `record_results`. Run from a checkout at the deployed sha:
  `python3 -m pytest -q docs/records/2026-12-03-nt8-e2e-roundtrip/test_nt8_e2e_roundtrip.py`.

Relies on: `BridgeStore.status / needs_attention / enqueue_bracket / read_back / enqueue_change / enqueue_cancel /
enqueue_close` (src/units/accounts/nt8/bridge_store.py), `nt8_contract_name` (src/units/accounts/nt8/client.py), and
`GET http://127.0.0.1:8001/api/bot/candles?symbol=MES&interval=5m` (src/web/api/routers/candles.py, the web API's IB path).
That feed measured ~15 min delayed on 2026-12-03, so the bracket is enqueued wide (L±10) and moved to fill∓4 after the fill.

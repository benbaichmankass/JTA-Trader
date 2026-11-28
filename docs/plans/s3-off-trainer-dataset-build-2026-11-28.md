# S3 — off-trainer dataset build + freshness gate (design note, not a build)

> **Doc status:** `unknown` · category `plan` · last verified `never` · registered in [`docs/DOCUMENT-INDEX.md`](../DOCUMENT-INDEX.md) · written 2026-11-28 by lane INFRA-BUILD-20261128 for row COMPUTE-TOPOLOGY-REVIEW (item S3 of [`compute-topology-design-2026-11-28.md`](compute-topology-design-2026-11-28.md) § 7); a design note, nothing here is built or verified
>
> **Gates this adds or changes:** none. The freshness check **withholds a stale shard from the publish and raises one flag** (the existing `MANIFEST.withheld` mechanism); it never stops a pipeline and flips no mode. Operator decision D3 (2026-11-28, verbatim in the topology doc § 10): keep Bybit, fetched from an always-on EU host.

## 1. What happens today (read from the files, 2026-11-28)

| Step | Where it runs | Fact (file) |
|---|---|---|
| Build `market_raw` (Bybit V5 klines via ccxt) then `market_features` per (symbol, timeframe), plus forecasts and funding/OI | **trainer VM**, inside `scripts/ops/build_trainer_datasets.sh` (the nightly cycle) | `build_bybit_raw` calls `build_family market_raw ... adapter=bybit_v5_offvm start=${MARKET_START} end=${MARKET_END}`; the adapter refuses unless `ICT_OFFVM_BUILD_HOST=1` (`ml/datasets/adapters/bybit_offvm.py`); `MARKET_START` is a rolling five years back |
| Publish to Kaggle | a **GitHub runner**, daily 06:40Z | `.github/workflows/ml-data-export-kaggle.yml` pulls the allowlisted shards (`scripts/research/market_data_export.py::ALLOW`) **from the trainer over SSH**, writes a `MANIFEST` (sha256, rows, first/last ts, `stale_days`), versions `metis-market-data`, then re-hashes it on a runner and in a Kaggle kernel |
| Staleness today | the manifest | a shard is shipped and **flagged** when `stale_days > 3.0` (`market_data_export.py` line ~222); a shard whose rows disagree with its own metadata is **withheld**. There is **no 36 h refusal** |
| Why not simply run the build on a GitHub runner | the feed | GitHub-hosted runners are geoblocked by Bybit (topology doc § 3, builds row); Binance-vision is a different feed and a model trained on it is not the model served on Bybit prices (decision D3 keeps Bybit) |
| The gateway VM | `ict-ib-gateway`, 1 OCPU / 6 GB, private IP 10.0.0.251 | reachable from runners only by `ProxyJump` through the live VM (pattern in `compute-util-telemetry.yml`, `vm-ib-gateway-selftest.yml`); it exists to keep the IB Java gateway isolated (the 2026-06-10 wedge cascade) |

## 2. The smallest change (recommended)

**Do not run the build on the gateway VM.** It is a 1-OCPU box whose job is isolation; a five-year, three-timeframe ccxt pull plus feature builds is exactly the load that wedged the live box in June. Use it for the one thing a geoblocked runner lacks, **an EU egress IP**:

1. A new workflow job (name `ml-data-build-offvm`, Tier 1: reads public data, writes only a staging artifact and the private Kaggle dataset) opens `ssh -N -D 1080 -J <user>@<live> <user>@10.0.0.251` (a SOCKS tunnel, no compute on either VM beyond forwarding a few MB/day) and runs the **same** builder (`build_family market_raw` / `market_features`, same adapter, same `MARKET_START`) on the **runner**, with the Bybit calls routed through the tunnel.
2. Output goes to the same staging layout `ml-data-export-kaggle.yml` already verifies and publishes; the trainer SSH pull in that workflow becomes the **fallback** source (keep it until step 5), not the primary.
3. `build_trainer_datasets.sh` is **not edited**: the trainer keeps building until the cutover (topology doc § 8), so the two producers can be compared.

Everything else in the nightly cycle (journal-derived families, `setup_labels`, `claude_judgments`) needs the live trade journal and is **not** part of S3 (it follows the journal-sync item, S4).

## 3. The freshness gate

At publish, per shard, compute `age_h = now - last_ts` from the shard's own metadata (the same `last_ts` the manifest records). **If `age_h > 36` the shard is withheld from this version** (the previous Kaggle version of that shard stays in place, so a reader never sees a hole), `MANIFEST.withheld` names it with `reason: stale_36h`, and the job posts **one** alert row (`post_alert.sh`, the existing path) per shard per day while it stays stale. The workflow itself finishes green with the other shards published: **a stale shard is contained per item and retried the next day, nothing halts** (CLAUDE.md "no halting").

Why 36 h: a daily build lands ~05:30Z; the 06:40Z publish then sees ~1 h of age; 36 h tolerates one missed night plus the build window and is shorter than today's 72 h flag, which is longer than a full missed weekend of regime-head training data. The bound is a constant in `market_data_export.py`, changeable without a design change.

## 4. Feed equivalence (R1) — the check the cutover depends on

The off-VM build must produce **the same bars** the trainer produces, or the trainer's retirement silently changes the training data. First run (one-off, before the trainer pull is demoted): build `BTCUSDT 1h` and `5m` over the same range both ways and compare per bar `(ts, open, high, low, close, volume)` on the overlap; the **PASS bar** is identical bars except at most the last (still-forming) bar. A mismatch blocks step 5, nothing else. This reuses the S1 parity machinery's idea (reference vs candidate) at the data layer; the candidate here is a *dataset*, not a model.

## 5. Steps, owner, tier

| # | Step | Tier | Waits on |
|---|---|---|---|
| S3a | **Reach probe**: from a runner, through the SOCKS tunnel, one `GET https://api.bybit.com/v5/market/kline?...limit=3`; record HTTP code and the egress country | 1 | a workflow dispatch; **the SSH key route to the gateway through the live VM is the existing one** |
| S3b | Build the job + the 36 h gate + tests (the gate is pure, unit-testable) | 1 | S3a green |
| S3c | Feed-equivalence run (§ 4) | 1 | S3b |
| S3d | Demote the trainer pull to fallback in `ml-data-export-kaggle.yml` | 1 (workflow) | S3c PASS |
| S3e | Schedule the new job on its own cron (06:10Z, before the 06:40Z publish) | 1 (a GitHub schedule; **no VM timer**) | S3d |

Nothing here edits a VM service, timer or unit; no Tier-2 step is needed for S3 itself. (The *trainer retirement* it unblocks is Tier-2 and is the cutover's decision, not this note's.)

## 6. What I have not verified (so none of it is a claim)

- **That ccxt routes through a SOCKS tunnel.** `bybit_offvm._build_exchange` builds `ccxt.bybit({apiKey, secret, enableRateLimit})` with no proxy setting; whether the pinned ccxt honours `ALL_PROXY`/`HTTPS_PROXY` or needs `exchange.socksProxy` is **unchecked** (S3a decides; the adapter hook is a three-line change if needed).
- **That the gateway's egress IP is allowed by Bybit.** The operator's D3 says "EU always-on host"; I have not checked where `ict-ib-gateway` egresses. S3a answers it.
- **The cost of the five-year pull on a runner** (calls and minutes). Estimate only: 5 y of 5m bars is ~525 k bars, ~525 calls of 1,000; not measured.
- **Whether `MANIFEST.withheld` is read by any consumer as "hard failure".** I read the exporter, not every reader; S3b greps for it before relying on it.

## 7. If no one decides

S3a is a read-only probe and is the only step with any uncertainty that could change the design (the Bybit reach). It needs a dispatch of a small one-shot workflow; it can be built now and dispatched by the manager. Absent that, S3 stays unbuilt and the trainer keeps producing the shards, so nothing degrades.

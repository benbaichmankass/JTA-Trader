#!/usr/bin/env bash
# READ-ONLY. PI-20261028-V8KBRR5H-0004 step 1: which setup_candidates datasets exist on the trainer, their label_version,
# label_cost_basis, build_params and row counts; which manifests consume them; disk headroom. Builds / writes nothing.
set -uo pipefail
cd /home/ubuntu/ict-trading-bot 2>/dev/null || { echo "NO REPO DIR"; exit 3; }
echo "HEAD: $(git rev-parse --short HEAD 2>/dev/null) branch $(git rev-parse --abbrev-ref HEAD 2>/dev/null)"
df -h . | tail -1
for root in datasets-out datasets-out-trainer /home/ubuntu/datasets-out; do
  [ -d "$root/setup_candidates" ] || continue
  echo "== root $root"
  for d in "$root"/setup_candidates/*/*/*; do
    [ -d "$d" ] || continue
    python3 - "$d" <<'PY'
import json, os, sys
d = sys.argv[1]
try:
    m = json.load(open(os.path.join(d, "metadata.json")))
except Exception as e:
    print(d, "NO METADATA", e); sys.exit()
n = None
for f in ("data.jsonl", "data.parquet"):
    p = os.path.join(d, f)
    if os.path.exists(p):
        n = (f, os.path.getsize(p))
        break
print(d, "| label_version", m.get("label_version"), "| cost_basis", m.get("label_cost_basis"), "| built", m.get("built_at") or m.get("created_at"),
      "| rows", m.get("row_count") or m.get("n_rows"), "| file", n)
print("   build_params:", json.dumps(m.get("build_params"))[:700])
PY
  done
done
echo "== consuming manifests (setup_candidates)"
grep -ln "setup_candidates" ml/configs/*.yaml ml/configs/retired/*.yaml 2>/dev/null | head -20
echo "== builder CLI help"
source .venv/bin/activate 2>/dev/null
python -m ml.datasets build --help 2>&1 | head -30
echo "== cost_policy label basis constants"
grep -n "label_cost_basis\|COST_NET\|cost_net" ml/datasets/families/setup_candidates.py | head -12

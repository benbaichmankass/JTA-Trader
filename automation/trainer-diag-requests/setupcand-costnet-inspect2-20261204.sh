#!/usr/bin/env bash
# READ-ONLY. PI-20261028-V8KBRR5H-0004 step 2: the trainer already has setup_candidates all/all v022/v023/v024 labelled
# triple-barrier-v2-costnet. Do their ROWS carry label_cost_basis, and has the p2pool-v2 manifest trained on one of them with a
# cost_gate.json that is not 'unstamped'? Writes nothing.
set -uo pipefail
cd /home/ubuntu/ict-trading-bot 2>/dev/null || { echo "NO REPO DIR"; exit 3; }
for v in v022 v023 v024; do
  f=datasets-out/setup_candidates/all/all/$v/data.jsonl
  echo "== $v rows by label_cost_basis / label_version"
  python3 - "$f" <<'PY'
import json, sys, collections
c = collections.Counter(); keys = None
for i, l in enumerate(open(sys.argv[1])):
    try:
        r = json.loads(l)
    except Exception:
        continue
    keys = keys or sorted(r)
    c[(r.get("label_cost_basis"), r.get("label_version"))] += 1
print(dict(c)); print("columns:", keys[:40] if keys else None)
PY
  python3 -c "import json;m=json.load(open('datasets-out/setup_candidates/all/all/$v/metadata.json'));print({k:m.get(k) for k in ('dataset_version','created_utc','git_sha','commit_sha','notes','label_version')})"
done
echo "== p2pool-v2 manifest dataset pin"
grep -n "version\|dataset" ml/configs/setup-candidates-metalabel-p2pool-v2.yaml | head -12
echo "== latest experiment runs of that manifest and their cost_gate.json"
ls -dt ml/experiments-runs/*p2pool-v2* 2>/dev/null | head -3 | while read d; do
  echo "-- $d"; ls "$d" | head -12
  [ -f "$d/cost_gate.json" ] && python3 -c "import json;print(json.dumps(json.load(open('$d/cost_gate.json')))[:900])"
done
echo "== registry entries for the manifest"
source .venv/bin/activate 2>/dev/null
python -m ml list-models --registry-root ml/registry-store 2>&1 | grep -i "setup.candidates\|p2pool" | head -10

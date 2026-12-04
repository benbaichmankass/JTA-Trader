#!/usr/bin/env bash
# READ-ONLY. The p2pool-v2 manifest's newest runs: the cost_gate.json verdict (eval_cost_bases must not contain 'unstamped').
set -uo pipefail
cd /home/ubuntu/ict-trading-bot 2>/dev/null || { echo "NO REPO DIR"; exit 3; }
R=ml/experiments-runs/setup-candidates-metalabel-p2pool-v2
for d in $(ls -1 "$R" | sort | tail -3); do
  echo "== $R/$d"
  ls "$R/$d" | tr '\n' ' '; echo
  if [ -f "$R/$d/cost_gate.json" ]; then python3 -c "import json;print(json.dumps(json.load(open('$R/$d/cost_gate.json')))[:1400])"; else echo "no cost_gate.json"; fi
done

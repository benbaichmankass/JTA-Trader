cd /home/ubuntu/ict-trading-bot 2>/dev/null || cd /opt/ict-trading-bot
echo "== lifecycle_state"; head -c 1500 runtime_logs/trainer/lifecycle_state.json; echo
echo "== lifecycle_results tail"; tail -n 6 runtime_logs/trainer/lifecycle_results.jsonl | cut -c1-500
echo "== cycle_progress"; head -c 1200 runtime_logs/trainer/cycle_progress_2026-12-04.json; echo
echo "== registry summary"
python3 - <<'PY'
import json,subprocess,collections,datetime
out=subprocess.run(["python3","-m","ml","list-models"],capture_output=True,text=True).stdout
try: ms=json.loads(out)
except Exception as e: print("parse fail",e,out[:200]); raise SystemExit
st=collections.Counter(); rows=[]
for m in ms:
    h=m.get("history") or []; last=h[-1] if h else {}
    stage=(m.get("status") or last.get("to_status"))
    st[stage]+=1
    mf=m.get("manifest",{}); fam=mf.get("dataset",{}).get("family")
    rows.append((m.get("model_id"),stage,fam,m.get("created_at","")[:10],last.get("at","")[:10]))
print("n_models",len(ms),dict(st))
fc=collections.Counter(r[2] for r in rows); print("by dataset family",dict(fc))
cut=(datetime.datetime.utcnow()-datetime.timedelta(days=7)).strftime("%Y-%m-%d")
rec=[r for r in rows if r[3]>=cut or r[4]>=cut]
print("created_or_transitioned_last_7d",len(rec))
for r in sorted(rec,key=lambda r:r[4],reverse=True)[:15]: print(r)
print("claude_judgments/desk-family models:",[r for r in rows if r[2] and ("claude" in r[2] or "desk" in r[2] or "judg" in r[2])][:8])
PY
echo "== dataset_builds for desk families"; grep -ciE 'claude_judgments|desk' runtime_logs/trainer/dataset_builds.jsonl 2>/dev/null; tail -n 3 runtime_logs/trainer/dataset_builds.jsonl 2>/dev/null | cut -c1-300

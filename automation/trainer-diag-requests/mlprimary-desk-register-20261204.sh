cd /home/ubuntu/ict-trading-bot 2>/dev/null || cd /opt/ict-trading-bot
echo "== start"; date -u
sudo systemctl start ict-trainer-git-sync.service 2>&1 | tail -2; sleep 25
echo "== head"; git log -1 --oneline
echo "== manifest version on trainer"; grep -n "version:" ml/configs/desk-ltr-outcome-baseline-v0.yaml 2>&1 | head -2
ls -la comms/desk/consumed.jsonl 2>&1; wc -l comms/desk/outcomes.jsonl comms/desk/consumed.jsonl 2>&1 | tail -3
[ -f .venv/bin/activate ] && source .venv/bin/activate
DB=data/trade_journal.db; [ -f "$DB" ] || DB=""
echo "== build claude_judgments v002 (same args as the nightly build, db=${DB:-none})"
python -m ml.datasets build claude_judgments --output-dir datasets-out --version v002 --source "comms-live-review+desk+trade_journal.db" --overwrite "comms_root=$PWD/comms" ${DB:+"db_path=$PWD/$DB"} 2>&1 | tail -4 | cut -c1-600
echo "== train desk-ltr-outcome-baseline-v0"
python -m ml train ml/configs/desk-ltr-outcome-baseline-v0.yaml --datasets-root datasets-out --experiments-root ml/experiments-runs --registry-root ml/registry-store 2>&1 | tail -16 | cut -c1-300
echo "== registry"
python -m ml list-models 2>/dev/null | python3 -c "
import sys,json
for m in json.load(sys.stdin):
    if 'desk-ltr' in m['model_id']:
        h=(m.get('history') or [{}])[-1]; print(m['model_id'], m.get('created_at','')[:19], h.get('to_status'), m.get('metrics') or '')"
echo "== end"; date -u

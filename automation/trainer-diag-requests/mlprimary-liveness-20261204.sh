cd /home/ubuntu/ict-trading-bot 2>/dev/null || cd /opt/ict-trading-bot
echo "== now"; date -u
echo "== cycle service"; systemctl is-active ict-trainer.service ict-trainer.timer 2>&1; systemctl list-timers --all 2>/dev/null | grep -i train | head -5
echo "== last cycle log lines"; ls -t runtime_logs/trainer 2>/dev/null | head -8
for f in $(ls -t runtime_logs/trainer/*.log 2>/dev/null | head -2); do echo "-- $f"; tail -15 "$f"; done
echo "== registry"; (python3 -m ml list-models 2>&1 | head -70)
echo "== registry mtimes"; ls -lt --time-style=long-iso ml/registry 2>/dev/null | head -12
echo "== desk dataset family built?"; ls -lt --time-style=long-iso data/ml/datasets 2>/dev/null | head -8; ls -lt data 2>/dev/null | head -5; grep -c . comms/desk/consumed.jsonl 2>/dev/null

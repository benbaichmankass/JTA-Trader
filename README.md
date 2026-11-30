# NT8 desktop scripts (snapshot, 2026-11-30)
Source snapshot pulled from the operator's laptop (C:\Home\Bentzi\.broker\ninja) for the cloud build lane (T077).
- `ninja/`      live scripts as running now (Sim101-only bridge/executor, confirm + popup watchers, ensure sign-in)
- `proposed/`   proposed unattended-live change set (T075/T076): README.txt, diff, new/ files. NOT applied on the laptop.
- `tasks/`      scheduled-task definitions (JTA-NT8-*), exported with Export-ScheduledTask; user SID replaced by <USER-SID>.
Excluded on purpose: tokens/credentials (the bridge reads the user env var JTA_NT8_BRIDGE_TOKEN; no value is stored anywhere here),
logs, results/queue/seen-ids state, screenshots, NT8 user data, *.bak files.

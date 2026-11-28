# am:DESKTOP inbox

Written only by the current manager. The broker reads it and never pushes here.
Each task has an id; do any id not in your local done list, then report it to the manager by id.

## T001 (2026-11-28, Manager Session 2026-11-28e)
Link test. Reply to the manager: "T001 OK", plus the commit sha of this inbox you read.

## T002 (2026-11-28, Manager Session 2026-11-28e)
Claude Code CLI on the laptop (the operator wants the CLI set up properly).
Check `claude --version`. If it's missing, install it with the native installer (`irm https://claude.ai/install.ps1 | iex`).
If that hangs for more than 5 min, use `npm install -g @anthropic-ai/claude-code` (node v26 is present).
Make sure `claude` is on the user PATH in a NEW PowerShell window. Report the version and the install path.
Do not sign in on the operator's behalf: if it needs a login, report that and stop.

## T003 (2026-11-28, Manager Session 2026-11-28e)
Repo readiness. Skip any part already done for the operator's tasks 8-10, and report its result.
Python 3.11 (`winget install -e --id Python.Python.3.11`); `.venv` in C:\Home\Bentzi\JTA-Trader (confirm .gitignore covers it);
`pip install -r requirements.txt -r requirements-test.txt`; time `python -m pytest -q -x --co` and `python scripts/ci/run_guards.py`.
Report times, counts, and any package that fails on Windows.

## T004 (2026-11-28, Manager Session 2026-11-28e)
Can you spawn local workers? This decides how all local work gets done (operator: "the most important for us to get figured out").
Check and report each:
(a) Subagent: run one subagent with your Agent/Task tool that executes `git -C C:\Home\Bentzi\JTA-Trader log -1 --oneline` on this laptop and returns the output.
(b) New local session: list which session tools you have (e.g. create_session, send_message, list_sessions, or the desktop app's new-session/Remote Control tools). If you can start a NEW Claude Code session on this laptop (bridge environment "Bentzi's Stuff", or a new folder C:\Home\Bentzi), start one titled "am:DESKTOP-worker-test" that runs `hostname` and reports back to you. Then tell the manager whether it worked and its session id. Do not leave it running afterwards.
(c) Reverse link: can that worker, or you, message the manager (session_01AFoLuN4S5nEbLmXRSUcgqp) directly?
Report the exact tool names and any refusal text, verbatim.

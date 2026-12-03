"""TRADER-DEPLOY-RESTART-BOUNDARY-AWARE: the helper's self-test, and the REAL shell block of deploy_pull_restart.sh run against it."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DAY = 1_800_000_000 - 1_800_000_000 % 86400


def test_helper_self_test():
    r = subprocess.run([sys.executable, str(ROOT / "scripts/ops/restart_boundary.py"), "--self-test"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def _block() -> str:
    sh = (ROOT / "scripts/deploy_pull_restart.sh").read_text()
    i = sh.index("    # TRADER-DEPLOY-RESTART-BOUNDARY-AWARE (2026-12-03)")
    j = sh.index('    TRADER_LOCK_FD=""', i)
    return sh[i:j]


def _run(tmp_path, now, force="0", active="active"):
    repo = tmp_path / "repo"
    (repo / "scripts/ops").mkdir(parents=True, exist_ok=True)
    (repo / "config").mkdir(exist_ok=True)
    (repo / "runtime_logs").mkdir(exist_ok=True)
    shutil.copy(ROOT / "scripts/ops/restart_boundary.py", repo / "scripts/ops/restart_boundary.py")
    (repo / "config/strategies.yaml").write_text("strategies:\n  a: {execution: live, timeframe: 1h}\n  b: {execution: live, timeframe: 4h}\n")
    script = ('set -euo pipefail\nTRADER_UNIT=ict-trader-live.service\nSYSTEMCTL=(bash -c "echo ' + active + '" --)\nDEPLOY_FORCE_RESTART=' + force +
              '\nfor unit in ict-trader-live.service; do\n' + _block() + '\n    echo RESTARTING\ndone\n')
    # the helper reads config/strategies.yaml relative to ITS repo root: the script is copied under the temp repo above
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "REPO_DIR": str(repo), "RESTART_BOUNDARY_NOW": str(now)}
    r = subprocess.run(["bash", "-c", script.replace("/usr/bin/python3", sys.executable)], cwd=repo, capture_output=True, text=True, env=env)
    return r, repo


def test_inside_a_bar_close_window_the_restart_is_deferred_not_skipped_forever(tmp_path):
    r, repo = _run(tmp_path, DAY + 5 * 3600 + 20)           # 05:00:20Z, 20 s after the 1h close
    assert r.returncode == 0, r.stdout + r.stderr
    assert "defer ict-trader-live.service" in r.stdout and "RESTARTING" not in r.stdout
    assert json.loads((repo / "runtime_logs/trader_restart_deferred.json").read_text())["count"] == 1
    # the same window again, then a third time: bounded, the 3rd goes ahead
    r2, _ = _run(tmp_path, DAY + 5 * 3600 + 40)
    r3, _ = _run(tmp_path, DAY + 5 * 3600 + 60)
    assert "defer" in r2.stdout and "RESTARTING" not in r2.stdout
    assert "RESTARTING" in r3.stdout and "defer ict-trader-live" not in r3.stdout


def test_outside_the_window_a_forced_deploy_and_a_stopped_unit_restart_as_before(tmp_path):
    assert "RESTARTING" in _run(tmp_path, DAY + 5 * 3600 + 1800)[0].stdout                      # 05:30, clear
    assert "RESTARTING" in _run(tmp_path, DAY + 5 * 3600 + 20, force="1")[0].stdout             # manual force bypasses
    assert "RESTARTING" in _run(tmp_path, DAY + 5 * 3600 + 20, active="inactive")[0].stdout     # a stopped unit is never held back

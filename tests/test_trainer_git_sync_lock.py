"""GIT-SYNC-PRUNE-STUCK: scripts/ops/trainer_git_sync.sh and deploy_pull_restart.sh share one lock around their git
mutations (MEASURED 2026-11-16 21:53:11Z: the unlocked trainer sync collided with ict-git-sync on .git/index.lock)."""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ops" / "trainer_git_sync.sh"


def _git_stub(tmp_path: Path) -> tuple[Path, Path]:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "git.log"
    stub = bindir / "git"
    stub.write_text(f'#!/bin/sh\necho "$@" >> {log}\nexit 0\n')
    stub.chmod(0o755)
    return bindir, log


def _run(tmp_path: Path, lock: Path, wait: str, bindir: Path):
    env = {**os.environ, "PATH": f"{bindir}:/usr/bin:/bin", "REPO_ROOT": str(tmp_path),
           "SYNC_LOCK_FILE": str(lock), "SYNC_LOCK_WAIT_S": wait}
    return subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, env=env, timeout=30)


def test_free_lock_runs_fetch_then_checkout(tmp_path):
    bindir, log = _git_stub(tmp_path)
    res = _run(tmp_path, tmp_path / "jta-sync.lock", "5", bindir)
    assert res.returncode == 0, res.stderr
    cmds = log.read_text().splitlines()
    assert cmds[0].startswith("fetch") and cmds[1].startswith("checkout"), cmds


def test_held_lock_times_out_exits_zero_and_runs_no_git(tmp_path):
    bindir, log = _git_stub(tmp_path)
    lock = tmp_path / "jta-sync.lock"
    holder = subprocess.Popen(["flock", str(lock), "sleep", "20"])
    try:
        time.sleep(0.5)
        res = _run(tmp_path, lock, "1", bindir)
    finally:
        holder.kill()
        holder.wait()
    assert res.returncode == 0, res.stderr
    assert "skipping this tick" in res.stdout
    assert not log.exists()


# ----------------------------------------------------------------------------------------------------------------------
# VM-OVERLAY-RESET-WINDOW (2026-12-03): ict-trainer-git-sync is installed on the TRADER VM too. Its
# `git checkout --force -B main origin/main` rewrote every overlaid config file with main's copy until a re-apply seconds
# later (MEASURED 18:45:27Z -> 18:45:32Z: the trader loaded main's accounts.yaml roster, tlt_pullback_1h on real money).
# Where an overlay exists the script must leave the work tree alone.
# ----------------------------------------------------------------------------------------------------------------------
MAIN_ROSTER = "accounts:\n  alpaca_live:\n    strategies: [tlt_pullback_1h, spy_trend]\n"
OVERLAID_ROSTER = "accounts:\n  alpaca_live:\n    strategies: [spy_trend]\n"


def _git(cwd: Path, *args: str) -> str:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}
    return subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True, text=True, env=env).stdout


def _overlaid_clone(tmp_path: Path) -> Path:
    """A clone of a main that carries the full roster, with config/accounts.yaml rewritten to the overlaid roster (what the
    overlay apply leaves on the VM: a locally modified tracked file)."""
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    (origin / "config").mkdir()
    (origin / "config" / "accounts.yaml").write_text(MAIN_ROSTER)
    _git(origin, "add", "-A")
    _git(origin, "commit", "-q", "-m", "main")
    repo = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(origin), str(repo))
    (repo / "config" / "accounts.yaml").write_text(OVERLAID_ROSTER)
    return repo


def _run_real(repo: Path, tmp_path: Path, overlay_dir: Path):
    env = {**os.environ, "REPO_ROOT": str(repo), "SYNC_LOCK_FILE": str(tmp_path / "jta-sync.lock"),
           "SYNC_LOCK_WAIT_S": "5", "VM_CONFIG_OVERLAY_DIR": str(overlay_dir)}
    return subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, env=env, timeout=60)


def test_overlay_present_leaves_overlaid_file_alone(tmp_path):
    repo = _overlaid_clone(tmp_path)
    overlay = tmp_path / "overlay"
    (overlay / "config").mkdir(parents=True)
    (overlay / "config" / "accounts.yaml").write_text("accounts:\n  alpaca_live:\n    strategies:\n      __remove__: [tlt_pullback_1h]\n")
    res = _run_real(repo, tmp_path, overlay)
    assert res.returncode == 0, res.stderr
    assert "ict-git-sync owns this work tree" in res.stdout
    # The bug: the force checkout put main's roster (tlt_pullback_1h on alpaca_live) back on disk.
    assert (repo / "config" / "accounts.yaml").read_text() == OVERLAID_ROSTER


def test_overlay_present_runs_no_git_at_all(tmp_path):
    bindir, log = _git_stub(tmp_path)
    overlay = tmp_path / "overlay"
    (overlay / "config").mkdir(parents=True)
    env = {**os.environ, "PATH": f"{bindir}:/usr/bin:/bin", "REPO_ROOT": str(tmp_path),
           "SYNC_LOCK_FILE": str(tmp_path / "jta-sync.lock"), "SYNC_LOCK_WAIT_S": "5", "VM_CONFIG_OVERLAY_DIR": str(overlay)}
    res = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, env=env, timeout=30)
    assert res.returncode == 0, res.stderr
    assert not log.exists(), log.read_text()


def test_control_no_overlay_the_checkout_still_syncs_the_trainer(tmp_path):
    """Control (the trainer VM: no overlay dir): the checkout runs and DOES rewrite a modified tracked file to main, so the
    test above can tell 'left alone' from 'the probe cannot see a rewrite'."""
    repo = _overlaid_clone(tmp_path)
    res = _run_real(repo, tmp_path, tmp_path / "no-overlay-here")
    assert res.returncode == 0, res.stderr
    assert (repo / "config" / "accounts.yaml").read_text() == MAIN_ROSTER

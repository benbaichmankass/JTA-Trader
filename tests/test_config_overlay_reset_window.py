"""VM-OVERLAY-RESET-WINDOW: `git reset --hard` must never rewrite an overlaid file (a reader sees overlay-over-main throughout)."""
import subprocess
import threading
from pathlib import Path

import yaml

from src.config import config_overlay as co


def _g(cwd, *a):
    return subprocess.run(["git", *a], cwd=str(cwd), check=True, capture_output=True, text=True).stdout


def _setup(tmp_path):
    origin = tmp_path / "origin"
    origin.mkdir()
    _g(origin, "init", "-q", "-b", "main")
    _g(origin, "config", "user.email", "t@t")
    _g(origin, "config", "user.name", "t")
    (origin / "config").mkdir()
    (origin / "config/s.yaml").write_text("a: 1\nb: 2\nmin_buffer_atr: 1.0\n")
    (origin / "other.txt").write_text("x\n")
    _g(origin, "add", "-A")
    _g(origin, "commit", "-qm", "c1")
    vm = tmp_path / "vm"
    _g(tmp_path, "clone", "-q", str(origin), str(vm))
    ov = tmp_path / "overlay"
    (ov / "config").mkdir(parents=True)
    (ov / "config/s.yaml").write_text("min_buffer_atr: 0.000001\n")
    return origin, vm, ov


def _enable_sparse(vm):
    """The VM's real shape: non-cone sparse checkout with the REAL deploy/vm-sparse-checkout patterns."""
    _g(vm, "config", "core.sparseCheckout", "true")
    (vm / ".git/info").mkdir(exist_ok=True)
    (vm / ".git/info/sparse-checkout").write_text(Path("deploy/vm-sparse-checkout").read_text())
    _g(vm, "read-tree", "-mu", "HEAD")


def _tick(vm, ov, origin_change, sparse_reapply=False):
    """One deploy tick the way deploy_pull_restart.sh orders it: fetch, prepare, protect, reset, apply, release."""
    _g(vm, "fetch", "-q", "origin")
    prep = vm.parent / "prep.json"
    state = vm.parent / "state.json"
    co.main(["prepare", "--overlay-dir", str(ov), "--repo-dir", str(vm), "--out", str(prep)])
    res = co.protect_overlaid_paths(ov, vm, state, prepared=co._read_json(prep))
    seen = []
    stop = threading.Event()

    def watch():
        while not stop.is_set():
            try:
                seen.append(yaml.safe_load((vm / "config/s.yaml").read_text()).get("min_buffer_atr"))
            except Exception:
                seen.append("torn")
    t = threading.Thread(target=watch)
    t.start()
    assert res["commit"], res
    _g(vm, "reset", "--hard", res["commit"])        # deploy_pull_restart.sh: the reset runs against origin/main minus overlaid paths
    _g(vm, "reset", "-q", "--mixed", "origin/main")  # then HEAD + index go to main; the work tree keeps the overlay copy
    if sparse_reapply:
        _g(vm, "read-tree", "-mu", "HEAD")      # deploy_pull_restart.sh re-applies the patterns right after the reset
    stop.set()
    t.join()
    co.apply_overlay_dir(ov, vm, prepared=co._read_json(prep))
    released = co.release_overlaid_paths(vm, state)
    return res, seen, released


def test_reset_never_exposes_mains_value_even_when_main_changed_the_file(tmp_path):
    origin, vm, ov = _setup(tmp_path)
    (vm / "config/s.yaml").write_text("a: 1\nb: 2\nmin_buffer_atr: 0.000001\n")   # the live, already-overlaid copy
    (origin / "config/s.yaml").write_text("a: 1\nb: 3\nmin_buffer_atr: 1.0\n")     # main changes the overlaid file
    _g(origin, "commit", "-qam", "c2")
    res, seen, released = _tick(vm, ov, True)
    assert res["protected"] == ["config/s.yaml"] and not res["skipped"]
    assert seen and set(seen) == {0.000001}, set(seen)           # main's 1.0 (and a torn read) never seen
    final = yaml.safe_load((vm / "config/s.yaml").read_text())
    assert final == {"a": 1, "b": 3, "min_buffer_atr": 0.000001}  # NEW main's b with the overlay's value
    assert released == {"checked": 1, "differs": [], "window": "0"}
    assert _g(vm, "rev-parse", "HEAD") == _g(origin, "rev-parse", "HEAD")
    assert _g(vm, "ls-files", "config/s.yaml").strip() == "config/s.yaml"      # tracked again, index at main


def test_other_files_still_update_and_unchanged_main_is_a_noop(tmp_path):
    origin, vm, ov = _setup(tmp_path)
    (vm / "config/s.yaml").write_text("a: 1\nb: 2\nmin_buffer_atr: 0.000001\n")
    (origin / "other.txt").write_text("y\n")
    _g(origin, "commit", "-qam", "c2")
    res, seen, _ = _tick(vm, ov, False)
    assert set(seen) == {0.000001}
    assert (vm / "other.txt").read_text() == "y\n"


def test_overlay_file_not_on_main_and_stale_state_are_safe(tmp_path):
    origin, vm, ov = _setup(tmp_path)
    (ov / "config/new.yaml").write_text("k: 1\n")
    res = co.protect_overlaid_paths(ov, vm, tmp_path / "st.json")
    assert "config/new.yaml" in res["skipped"]
    assert res["protected"] == ["config/s.yaml"] and res["commit"]            # the file main has is protected, the new one is not
    assert co.release_overlaid_paths(vm, tmp_path / "st.json")["checked"] == 1
    assert co.release_overlaid_paths(vm, tmp_path / "st.json")["window"] == "n/a"   # state gone: a second release is harmless
    # nothing on main to protect -> no commit, the caller resets plainly
    (ov / "config/s.yaml").unlink()
    none = co.protect_overlaid_paths(ov, vm, tmp_path / "st2.json")
    assert none["commit"] is None and not none["protected"]


def test_with_sparse_checkout_on_the_reset_and_the_reapply_still_never_expose_mains_value(tmp_path):
    origin, vm, ov = _setup(tmp_path)
    _enable_sparse(vm)
    (vm / "config/s.yaml").write_text("a: 1\nb: 2\nmin_buffer_atr: 0.000001\n")
    (origin / "config/s.yaml").write_text("a: 1\nb: 3\nmin_buffer_atr: 1.0\n")
    _g(origin, "commit", "-qam", "c2")
    res, seen, released = _tick(vm, ov, True, sparse_reapply=True)
    assert res["protected"] == ["config/s.yaml"], res
    assert seen and set(seen) == {0.000001}, set(seen)
    assert yaml.safe_load((vm / "config/s.yaml").read_text()) == {"a": 1, "b": 3, "min_buffer_atr": 0.000001}


def test_sparse_control_without_protect_does_rewrite(tmp_path):
    origin, vm, ov = _setup(tmp_path)
    _enable_sparse(vm)
    (vm / "config/s.yaml").write_text("a: 1\nb: 2\nmin_buffer_atr: 0.000001\n")
    (origin / "config/s.yaml").write_text("a: 1\nb: 3\nmin_buffer_atr: 1.0\n")
    _g(origin, "commit", "-qam", "c2")
    _g(vm, "fetch", "-q", "origin")
    _g(vm, "reset", "--hard", "origin/main")
    assert yaml.safe_load((vm / "config/s.yaml").read_text())["min_buffer_atr"] == 1.0


def test_the_deploy_script_block_end_to_end_with_no_git_identity(tmp_path):
    """Runs the REAL shell block of deploy_pull_restart.sh (protect -> reset -> mixed reset) in a sparse repo with no git user."""
    import shutil
    origin, vm, ov = _setup(tmp_path)
    _enable_sparse(vm)
    (vm / "config/s.yaml").write_text("a: 1\nb: 2\nmin_buffer_atr: 0.000001\n")
    (origin / "config/s.yaml").write_text("a: 1\nb: 3\nmin_buffer_atr: 1.0\n")
    _g(origin, "commit", "-qam", "c2")
    _g(vm, "fetch", "-q", "origin")
    root = Path(__file__).resolve().parents[1]
    for f in ("src/__init__.py", "src/config/__init__.py", "src/config/config_overlay.py"):
        (vm / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(root / f, vm / f)
    sh = (root / "scripts/deploy_pull_restart.sh").read_text()
    block = sh[sh.index('OVERLAY_PROTECT_STATE="$(dirname'):sh.index('echo ">>> [timing] hard-reset done"')]
    env = {"REPO_DIR": str(vm), "VM_CONFIG_OVERLAY_DIR": str(ov), "OVERLAY_PREP_FILE": str(tmp_path / "prep.json"),
           "PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": str(tmp_path), "PYTHONPATH": str(vm),
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
    subprocess.run(["python3", "-m", "src.config.config_overlay", "prepare", "--overlay-dir", str(ov), "--repo-dir", str(vm),
                    "--out", str(tmp_path / "prep.json")], cwd=vm, env=env, check=True)
    r = subprocess.run(["bash", "-c", "set -euo pipefail; cd $REPO_DIR; " + block], cwd=vm, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "protected overlaid paths from the reset" in r.stdout, r.stdout
    assert yaml.safe_load((vm / "config/s.yaml").read_text())["min_buffer_atr"] == 0.000001   # the reset never touched it
    assert _g(vm, "rev-parse", "HEAD") == _g(vm, "rev-parse", "origin/main")


def test_a_tick_that_died_between_the_two_resets_is_repaired_and_the_synthetic_sha_is_never_deployed(tmp_path):
    """HEAD left on the synthetic commit: the next tick's pre-sync repair moves it back to the real parent, and the post-reset
    guards never let the synthetic commit stand as HEAD (so it can never be recorded as deployed_sha)."""
    root = Path(__file__).resolve().parents[1]
    sh = (root / "scripts/deploy_pull_restart.sh").read_text()
    # the subject the shell checks is the subject the module writes
    subj = sh.split('OVERLAY_PROTECT_SUBJECT="', 1)[1].split('"', 1)[0]
    assert subj in (root / "src/config/config_overlay.py").read_text()
    origin, vm, ov = _setup(tmp_path)
    (vm / "config/s.yaml").write_text("a: 1\nb: 2\nmin_buffer_atr: 0.000001\n")
    (origin / "config/s.yaml").write_text("a: 1\nb: 3\nmin_buffer_atr: 1.0\n")
    _g(origin, "commit", "-qam", "c2")
    _g(vm, "fetch", "-q", "origin")
    res = co.protect_overlaid_paths(ov, vm, tmp_path / "st.json")
    _g(vm, "reset", "--hard", res["commit"])                 # ...and the tick dies here, before `reset --mixed origin/main`
    assert _g(vm, "log", "-1", "--format=%s", "HEAD").strip() == subj
    real_parent = _g(vm, "rev-parse", "HEAD^").strip()
    assert real_parent == _g(vm, "rev-parse", "origin/main").strip()
    # the pre-sync repair block (exact text from the script)
    i = sh.index('if [ "$(git log -1 --format=%s HEAD 2>/dev/null || true)" = "${OVERLAY_PROTECT_SUBJECT}" ]; then')
    j = sh.index("PRE_SYNC_HEAD=$(git rev-parse HEAD")
    r = subprocess.run(["bash", "-c", f'set -euo pipefail; OVERLAY_PROTECT_SUBJECT="{subj}"; ' + sh[i:j]], cwd=vm,
                       capture_output=True, text=True, env={"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": str(tmp_path),
                                                            "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert _g(vm, "rev-parse", "HEAD").strip() == real_parent
    assert _g(vm, "log", "-1", "--format=%s", "HEAD").strip() != subj
    # the guards after the reset and at the post-sync check (exact text) turn a synthetic HEAD into origin/main
    _g(vm, "reset", "--hard", res["commit"])
    g = sh[sh.index('# the synthetic commit must never remain HEAD'):sh.index('echo ">>> [timing] hard-reset done"')]
    r2 = subprocess.run(["bash", "-c", "set -euo pipefail; " + g], cwd=vm, capture_output=True, text=True,
                        env={"PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": str(tmp_path),
                             "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"})
    assert r2.returncode == 0, r2.stdout + r2.stderr
    assert _g(vm, "rev-parse", "HEAD").strip() == real_parent


def test_synthetic_tree_is_origin_main_minus_the_overlaid_paths_without_read_tree(tmp_path, monkeypatch):
    """12:39Z and 12:44Z 2026-12-03: `git read-tree origin/main` into a temp index timed out at 120 s on the VM, so protect made no
    commit and each tick lost two minutes. The tree is now built with ls-tree + mktree on the directories along the paths only."""
    origin, vm, ov = _setup(tmp_path)
    (origin / "config/sub").mkdir()
    (origin / "config/sub/n.yaml").write_text("k: 1\n")
    (origin / "config/keep.yaml").write_text("x: 1\n")
    _g(origin, "add", "-A")
    _g(origin, "commit", "-qm", "c2")
    _g(vm, "fetch", "-q", "origin")
    calls = []
    real = co._git
    monkeypatch.setattr(co, "_git", lambda repo, *a, **kw: (calls.append(a[0]), real(repo, *a, **kw))[1])
    tree = co._tree_without(vm, "origin/main^{tree}", ["config/s.yaml", "config/sub/n.yaml"])
    names = set(_g(vm, "ls-tree", "-r", "--name-only", tree).split())
    full = set(_g(vm, "ls-tree", "-r", "--name-only", "origin/main").split())
    assert names == full - {"config/s.yaml", "config/sub/n.yaml"} and "config/keep.yaml" in names and "other.txt" in names
    assert "read-tree" not in calls and "update-index" not in calls
    # an end-to-end tick still works and never calls read-tree
    (ov / "config/new.yaml").write_text("k: 1\n")
    calls.clear()
    res = co.protect_overlaid_paths(ov, vm, tmp_path / "st.json")
    assert res["commit"] and "read-tree" not in calls

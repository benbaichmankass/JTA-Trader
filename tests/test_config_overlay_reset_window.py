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


def _tick(vm, ov, origin_change):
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
    _g(vm, "reset", "--hard", "origin/main")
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
    assert released == ["config/s.yaml"]
    assert "S" not in {ln[:1] for ln in _g(vm, "ls-files", "-v").splitlines() if "config/s.yaml" in ln}
    assert _g(vm, "rev-parse", "HEAD") == _g(origin, "rev-parse", "HEAD")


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
    assert co.release_overlaid_paths(vm, tmp_path / "st.json") == res["protected"]
    assert co.release_overlaid_paths(vm, tmp_path / "st.json") == []        # idempotent, state removed

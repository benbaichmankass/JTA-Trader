"""VM-OVERLAY-FIELD-LEVEL: the overlay holds only overridden keys and is deep-merged over main's file."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import yaml

from src.config import config_overlay as co

MAIN = """\
# main comment
accounts:
  a:
    mode: dry_run
    risk: {cap: 3}
    strategies: [s1, s2]
  b:
    mode: live
    strategies: [s1]
"""


def _git_repo(tmp_path: Path, files: dict) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    for rel, txt in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(txt)
    for cmd in (["git", "init", "-q"], ["git", "add", "-A"],
                ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "m"]):
        subprocess.run(cmd, cwd=repo, check=True, capture_output=True)
    return repo


def test_merge_is_field_level_and_later_main_changes_flow_through():
    ov = {"accounts": {"a": {"mode": "live"}}}
    base = yaml.safe_load(MAIN)
    out = co.merge(base, ov)
    assert out["accounts"]["a"]["mode"] == "live"
    assert out["accounts"]["a"]["risk"] == {"cap": 3}           # untouched sibling flows through
    base2 = yaml.safe_load(MAIN.replace("cap: 3", "cap: 5"))     # main changes later
    assert co.merge(base2, ov)["accounts"]["a"]["risk"] == {"cap": 5}
    assert base["accounts"]["a"]["mode"] == "dry_run"            # inputs not mutated


def test_list_patch_and_delete_and_new_key():
    base = yaml.safe_load(MAIN)
    ov = {"accounts": {"a": {"strategies": {"__append__": ["s3"], "__remove__": ["s1"]}, "risk": co.DELETE},
                       "c": {"mode": "live"}}}
    out = co.merge(base, ov)
    assert out["accounts"]["a"]["strategies"] == ["s2", "s3"]
    assert "risk" not in out["accounts"]["a"]
    assert out["accounts"]["c"] == {"mode": "live"}
    # a plain list replaces; __set__ replaces
    assert co.merge(base, {"accounts": {"b": {"strategies": ["x"]}}})["accounts"]["b"]["strategies"] == ["x"]
    assert co.merge(base, {"accounts": {"b": {"strategies": {"__set__": ["y"]}}}})["accounts"]["b"]["strategies"] == ["y"]


def test_analyse_reports_removable_and_new_keys():
    base = yaml.safe_load(MAIN)
    ov = {"accounts": {"a": {"mode": "dry_run", "risk": {"cap": 9}}, "z": {"mode": "live"}, "b": {"strategies": {"__append__": ["s1"]}}}}
    rep = co.analyse(base, ov)
    assert "/accounts/a/mode" in rep["removable"]
    assert "/accounts/b/strategies" in rep["removable"]
    assert "/accounts/a/risk/cap" in rep["overrides"]
    assert rep["new_keys"] == ["/accounts/z"]


def test_reduce_round_trips_a_whole_file_overlay():
    base = yaml.safe_load(MAIN)
    whole = yaml.safe_load(MAIN.replace("mode: dry_run", "mode: live").replace("[s1, s2]", "[s1, s2, s9]") + "  c:\n    mode: live\n")
    del whole["accounts"]["b"]["mode"]
    red = co.reduce_overlay(base, whole)
    assert red["accounts"]["a"]["strategies"] == {"__append__": ["s9"]}
    assert red["accounts"]["b"]["mode"] == co.DELETE
    assert co.merge(base, red) == whole
    assert co.reduce_overlay(base, base) is None


def test_apply_dir_merges_writes_report_and_keeps_main_comments_when_noop(tmp_path):
    repo = _git_repo(tmp_path, {"config/accounts.yaml": MAIN, "config/other.yaml": "k: 1\n"})
    ovd = tmp_path / "overlay"
    (ovd / "config").mkdir(parents=True)
    (ovd / "config/accounts.yaml").write_text("accounts:\n  a:\n    mode: live\n")
    (ovd / "config/other.yaml").write_text("k: 1\n")             # identical to main: removable, file untouched
    (ovd / "config/notes.json").write_text('{"x": 1}')           # non-YAML: whole-file copy
    rep = co.apply_overlay_dir(ovd, repo, alert_fn=lambda *a: pytest.fail("no alert expected"))
    merged = yaml.safe_load((repo / "config/accounts.yaml").read_text())
    assert merged["accounts"]["a"]["mode"] == "live" and merged["accounts"]["b"]["mode"] == "live"
    assert merged["accounts"]["a"]["strategies"] == ["s1", "s2"]
    assert (repo / "config/other.yaml").read_text() == "k: 1\n"
    assert (repo / "config/notes.json").read_text() == '{"x": 1}'
    f = rep["files"]
    assert f["config/accounts.yaml"]["status"] == "merged"
    assert f["config/other.yaml"]["status"] == "noop" and f["config/other.yaml"]["removable"] == ["/k"]
    assert f["config/notes.json"]["status"] == "whole_file_copy"
    assert json.loads((tmp_path / co.REPORT_NAME).read_text())["files"]["config/accounts.yaml"]["overrides_count"] == 1
    # idempotent against a re-run on the already-merged file (main read from git, not from disk)
    co.apply_overlay_dir(ovd, repo)
    assert yaml.safe_load((repo / "config/accounts.yaml").read_text()) == merged


@pytest.mark.parametrize("bad", ["accounts: [unclosed\n", "", "- just\n- a list\n", "a: b: c\n"])
def test_malformed_overlay_falls_back_to_main_never_empty_and_alerts_once(tmp_path, bad):
    repo = _git_repo(tmp_path, {"config/accounts.yaml": MAIN})
    ovd = tmp_path / "overlay"
    (ovd / "config").mkdir(parents=True)
    (ovd / "config/accounts.yaml").write_text(bad)
    # the working copy carries a stale overlay result; main must be what remains after a failed apply
    alerts = []
    rep = co.apply_overlay_dir(ovd, repo, alert_fn=lambda k, rel, msg: alerts.append((k, rel)))
    assert rep["files"]["config/accounts.yaml"]["status"] == "malformed"
    assert (repo / "config/accounts.yaml").read_text() == MAIN
    assert alerts == [("config_overlay_malformed", "config/accounts.yaml")]
    co.apply_overlay_dir(ovd, repo, alert_fn=lambda *a: alerts.append(a))   # same content: no second alert
    assert len(alerts) == 1
    (ovd / "config/accounts.yaml").write_text(bad + "# changed\n")           # new content: alert again
    co.apply_overlay_dir(ovd, repo, alert_fn=lambda k, rel, msg: alerts.append((k, rel)))
    assert len(alerts) == 2


def test_unexpected_exception_is_contained(tmp_path):
    repo = _git_repo(tmp_path, {"config/accounts.yaml": MAIN})
    ovd = tmp_path / "overlay"
    (ovd / "config").mkdir(parents=True)
    (ovd / "config/accounts.yaml").write_text("accounts:\n  a:\n    mode: live\n")

    def boom(*_a):
        raise RuntimeError("git exploded")

    rep = co.apply_overlay_dir(ovd, repo, main_text_fn=boom, alert_fn=lambda *a: None)
    assert rep["files"]["config/accounts.yaml"]["status"] == "malformed"
    assert (repo / "config/accounts.yaml").read_text() == MAIN


def test_overlay_new_file_main_lacks_is_copied_whole(tmp_path):
    repo = _git_repo(tmp_path, {"config/a.yaml": "k: 1\n"})
    ovd = tmp_path / "overlay"
    (ovd / "config").mkdir(parents=True)
    (ovd / "config/brand_new.yaml").write_text("z: 2\n")
    rep = co.apply_overlay_dir(ovd, repo)
    assert rep["files"]["config/brand_new.yaml"]["status"] == "whole_file_copy"
    assert (repo / "config/brand_new.yaml").read_text() == "z: 2\n"


def test_cli_apply_exits_zero_even_when_overlay_is_broken(tmp_path):
    repo = _git_repo(tmp_path, {"config/a.yaml": "k: 1\n"})
    ovd = tmp_path / "overlay"
    (ovd / "config").mkdir(parents=True)
    (ovd / "config/a.yaml").write_text("k: [\n")
    assert co.main(["apply", "--overlay-dir", str(ovd), "--repo-dir", str(repo)]) == 0
    assert (repo / "config/a.yaml").read_text() == "k: 1\n"


def test_real_repo_files_round_trip_through_the_dump():
    """The dump must be lossless for the real config files an overlay will rewrite."""
    root = Path(__file__).resolve().parents[2] / "config"
    for name in ("strategies.yaml", "accounts.yaml", "instruments.yaml", "prop_platforms.yaml"):
        p = root / name
        if not p.exists():
            continue
        text = p.read_text()
        data = yaml.safe_load(text)
        assert yaml.safe_load(co._dump(data)) == data


def test_migrate_plans_then_applies_with_backup_and_verified_reduction(tmp_path):
    repo = _git_repo(tmp_path, {"config/accounts.yaml": MAIN, "config/other.yaml": "k: 1\nj: 2\n", "config/same.yaml": "q: 1\n"})
    root = tmp_path / "vm"
    ovd = root / "overlay"
    (ovd / "config").mkdir(parents=True)
    (ovd / "config/other.yaml").write_text("k: 1\nj: 3\nnew: 4\n")        # whole copy with overrides
    (ovd / "config/same.yaml").write_text("q: 1\n")                       # identical to main
    whole_acc = root / "accounts.yaml"                                    # the ACCOUNTS_YAML_PATH copy
    whole_acc.write_text(MAIN.replace("mode: dry_run", "mode: live"))
    plan = co.migrate_whole_file_overlays(ovd, repo, accounts_whole=whole_acc, apply=False)
    assert plan["files"]["config/other.yaml"]["status"] == "reducible"
    assert plan["files"]["config/same.yaml"]["status"] == "identical_to_main"
    assert plan["files"]["config/accounts.yaml"]["overrides"] == ["/accounts/a/mode"]
    assert (ovd / "config/other.yaml").read_text() == "k: 1\nj: 3\nnew: 4\n"   # dry run wrote nothing
    plan = co.migrate_whole_file_overlays(ovd, repo, accounts_whole=whole_acc, apply=True, stamp="T")
    assert yaml.safe_load((ovd / "config/other.yaml").read_text()) == {"j": 3, "new": 4}
    assert not (ovd / "config/same.yaml").exists()
    assert yaml.safe_load((ovd / "config/accounts.yaml").read_text()) == {"accounts": {"a": {"mode": "live"}}}
    assert (root / "overlay-backup/T/config__other.yaml").exists()
    # the migrated overlay yields the same effective config as the old whole files did
    co.apply_overlay_dir(ovd, repo, alert_fn=lambda *a: None)
    assert yaml.safe_load((repo / "config/other.yaml").read_text()) == {"k": 1, "j": 3, "new": 4}
    assert yaml.safe_load((repo / "config/accounts.yaml").read_text())["accounts"]["a"]["mode"] == "live"


def test_prepared_merge_is_used_when_keys_match_and_ignored_when_stale(tmp_path):
    repo = _git_repo(tmp_path, {"config/accounts.yaml": MAIN})
    ovd = tmp_path / "overlay"
    (ovd / "config").mkdir(parents=True)
    (ovd / "config/accounts.yaml").write_text("accounts:\n  a:\n    mode: live\n")
    prep = co.prepare_overlay_dir(ovd, repo, ref="HEAD")
    assert yaml.safe_load(prep["config/accounts.yaml"]["text"])["accounts"]["a"]["mode"] == "live"
    assert (repo / "config/accounts.yaml").read_text() == MAIN                   # prepare touches nothing
    sentinel = dict(prep["config/accounts.yaml"], text="accounts: {sentinel: 1}\n")
    co.apply_overlay_dir(ovd, repo, prepared={"config/accounts.yaml": sentinel})
    assert (repo / "config/accounts.yaml").read_text() == "accounts: {sentinel: 1}\n"   # matching key -> used as-is
    stale = dict(sentinel, key="stale")
    co.apply_overlay_dir(ovd, repo, prepared={"config/accounts.yaml": stale})
    assert yaml.safe_load((repo / "config/accounts.yaml").read_text())["accounts"]["b"]["mode"] == "live"  # recomputed


def test_apply_leaves_no_temp_files_and_replaces_atomically(tmp_path, monkeypatch):
    repo = _git_repo(tmp_path, {"config/accounts.yaml": MAIN, "config/n.json": "{}"})
    ovd = tmp_path / "overlay"
    (ovd / "config").mkdir(parents=True)
    (ovd / "config/accounts.yaml").write_text("accounts:\n  a:\n    mode: live\n")
    (ovd / "config/n.json").write_text('{"x": 1}')
    replaced = []
    real = co.os.replace
    monkeypatch.setattr(co.os, "replace", lambda a, b: (replaced.append(Path(b).name), real(a, b))[1])
    co.apply_overlay_dir(ovd, repo)
    assert sorted(replaced) == sorted(["accounts.yaml", "n.json", co.REPORT_NAME])      # every write is a rename, none in place
    assert not list((repo / "config").glob("*.tmp"))


def test_cli_prepare_then_apply_with_prepared(tmp_path):
    repo = _git_repo(tmp_path, {"config/a.yaml": "k: 1\nj: 2\n"})
    ovd = tmp_path / "overlay"
    (ovd / "config").mkdir(parents=True)
    (ovd / "config/a.yaml").write_text("j: 3\n")
    out = tmp_path / "prep.json"
    assert co.main(["prepare", "--overlay-dir", str(ovd), "--repo-dir", str(repo), "--ref", "HEAD", "--out", str(out)]) == 0
    assert co.main(["apply", "--overlay-dir", str(ovd), "--repo-dir", str(repo), "--prepared", str(out)]) == 0
    assert yaml.safe_load((repo / "config/a.yaml").read_text()) == {"k": 1, "j": 3}

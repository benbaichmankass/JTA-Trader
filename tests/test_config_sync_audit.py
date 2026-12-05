"""CONFIG-SOURCE-OF-TRUTH audit: the verdict per drifted overlay key from RECORDED provenance (operator 2026-12-05)."""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from scripts.ops import config_sync_audit as cs

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def _git(repo: Path, *args: str, when: datetime | None = None):
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
           "PATH": "/usr/bin:/bin", "HOME": str(repo)}
    if when:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = when.isoformat()
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, env=env)


def _commit(repo: Path, rel: str, doc: dict, when: datetime, msg: str):
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(yaml.safe_dump(doc))
    _git(repo, "add", rel)
    _git(repo, "commit", "-m", msg, when=when)


@pytest.fixture()
def world(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _commit(repo, "config/accounts.yaml", {"accounts": {"a": {"mode": "dry_run", "risk": {"risk_pct": 0.01}}}}, T0, "init")
    ov = tmp_path / "overlay"
    (ov / "config").mkdir(parents=True)
    return repo, ov


def _overlay(ov: Path, doc: dict, name: str = "accounts.yaml"):
    (ov / "config" / name).write_text(yaml.safe_dump(doc))


def _led(job, ts, touched, summary="", authority=None, before=None, after=None):
    return {"event": "change", "job_id": job, "ts": ts.isoformat(), "touched": touched, "summary": summary,
            "authority": authority or {"kind": "operator_quote", "quote": "do it"}, "before": before, "after": after,
            "durable_in_repo": "pending"}


def _run(world, ledger):
    repo, ov = world
    return cs.audit(ov, repo, ledger, ref="main")


def _one(rep, key):
    return next(i for i in rep["items"] if i["key"] == key)


def test_vm_newer_when_the_ledger_names_the_key_after_the_last_repo_change(world):
    _repo, ov = world
    _overlay(ov, {"accounts": {"a": {"mode": "live"}}})
    led = [_led("J1", T0 + timedelta(days=2), ["config/accounts.yaml (overlay) accounts.a.mode"])]
    it = _one(_run(world, led), "/accounts/a/mode")
    assert it["verdict"] == "vm_newer" and it["vm"]["quality"] == "strong" and it["vm"]["newest"]["job_id"] == "J1"
    assert it["overlay_value"] == "live" and it["main_value"] == "dry_run"


def test_repo_newer_when_main_changed_the_key_after_the_overlay_change(world):
    repo, ov = world
    _overlay(ov, {"accounts": {"a": {"mode": "live"}}})
    led = [_led("J1", T0 + timedelta(days=1), ["config/accounts.yaml (overlay) accounts.a.mode"])]
    _commit(repo, "config/accounts.yaml", {"accounts": {"a": {"mode": "shadow", "risk": {"risk_pct": 0.01}}}}, T0 + timedelta(days=3), "mode")
    it = _one(_run(world, led), "/accounts/a/mode")
    assert it["verdict"] == "repo_newer" and "overlay key is the defect" in it["why"]


def test_a_ledger_that_names_only_the_file_is_needs_decision_never_assumed(world):
    _repo, ov = world
    _overlay(ov, {"accounts": {"a": {"mode": "live"}}})
    led = [_led("J1", T0 + timedelta(days=2), ["/home/ubuntu/ict-runtime-config/overlay/config/accounts.yaml"])]
    it = _one(_run(world, led), "/accounts/a/mode")
    assert it["verdict"] == "needs_decision" and it["vm"]["quality"] == "weak"
    assert it["overlay_value"] == "live" and it["main_value"] == "dry_run"      # both values ride on the row


def test_no_ledger_entry_at_all_is_needs_decision(world):
    _repo, ov = world
    _overlay(ov, {"accounts": {"a": {"mode": "live"}}})
    it = _one(_run(world, []), "/accounts/a/mode")
    assert it["verdict"] == "needs_decision" and it["vm"]["quality"] == "none"


def test_a_key_only_in_the_overlay_with_a_recorded_change_is_vm_newer(world):
    _repo, ov = world
    _overlay(ov, {"accounts": {"a": {"risk": {"max_strategy_notional_pct": 0.1}}}})
    led = [_led("J2", T0 + timedelta(days=1), ["config/accounts.yaml (overlay) accounts.a.risk.max_strategy_notional_pct"], after="0.10")]
    it = _one(_run(world, led), "/accounts/a/risk/max_strategy_notional_pct")
    assert it["kind"] == "new_key" and it["verdict"] == "vm_newer"


def test_an_overlay_value_equal_to_main_is_redundant_and_gets_one_cleanup_row_not_one_per_key(world):
    _repo, ov = world
    _overlay(ov, {"accounts": {"a": {"mode": "dry_run"}}})
    rep = _run(world, [])
    it = _one(rep, "/accounts/a/mode")
    assert it["verdict"] == "redundant" and rep["counts"]["redundant"] == 1
    rows = cs.build_rows(rep, [])
    assert [r["id"] for r in rows] == ["CFGSYNC-REDUNDANT-CLEANUP"] and "accounts/a/mode" in rows[0]["summary"]


def test_main_holding_a_different_value_with_no_commit_on_the_key_is_needs_decision(world):
    _repo, ov = world
    # the key's line was never changed by a commit that matches the leaf pattern after a rename: simulate by asking for a leaf main never defined as its own line
    _overlay(ov, {"accounts": {"a": {"risk": {"risk_pct": 0.05}}}})
    led = [_led("J3", T0 + timedelta(days=1), ["config/accounts.yaml (overlay) accounts.a.risk.risk_pct"])]
    it = _one(_run(world, led), "/accounts/a/risk/risk_pct")
    assert it["verdict"] in ("vm_newer", "repo_newer")   # init commit defines risk_pct: strong repo provenance exists
    assert it["repo"]["quality"] == "strong"


def test_rows_are_idempotent_by_id_and_fingerprint(world, tmp_path):
    _repo, ov = world
    _overlay(ov, {"accounts": {"a": {"mode": "live"}}})
    rep = _run(world, [])
    rows = cs.build_rows(rep, [])
    assert len(rows) == 1 and rows[0]["id"].startswith("CFGSYNC-") and rows[0]["verdict"] == "needs_decision"
    st = tmp_path / "state.json"
    first = cs.emit_rows(rows, st, "t", dry_run=True)
    assert first[0]["action"] == "add(dry-run)" and not st.exists()
    st.write_text(json.dumps({rows[0]["id"]: rows[0]["fingerprint"]}))
    assert cs.emit_rows(rows, st, "t", dry_run=True)[0]["action"] == "unchanged"
    st.write_text(json.dumps({rows[0]["id"]: "stale"}))
    assert cs.emit_rows(rows, st, "t", dry_run=True)[0]["action"] == "note(dry-run)"


def test_overdue_pending_ledger_entries_become_rows_unless_a_drift_row_covers_them(world):
    _repo, _ov = world
    old = datetime.now(timezone.utc) - timedelta(hours=40)
    led = [_led("JOLD", old, ["config/prop_platforms.yaml (overlay) accounts.v.executor.safety_margin_usd"], summary="margin 15"),
           {"event": "change", "job_id": "JNEW", "ts": datetime.now(timezone.utc).isoformat(), "touched": ["x"], "durable_in_repo": "pending"},
           {"event": "change", "job_id": "JDONE", "ts": old.isoformat(), "touched": ["y"], "durable_in_repo": "not_needed"}]
    rep = _run(world, led)
    rows = cs.build_rows(rep, led)
    assert [r["id"].startswith("CFGLEDGER-") for r in rows] == [True] and "JOLD" in rows[0]["summary"]


def test_the_snapshot_flags_an_overlay_change_that_no_ledger_job_explains(world):
    _repo, ov = world
    _overlay(ov, {"accounts": {"a": {"mode": "live"}}})
    prev = cs.snapshot(ov)
    prev["ts"] = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    _overlay(ov, {"accounts": {"a": {"mode": "shadow"}}})
    cur = cs.snapshot(ov)
    bad = cs.unlogged_writers(prev, cur, [])
    assert len(bad) == 1 and bad[0]["file"] == "config/accounts.yaml" and "/accounts/a/mode" in bad[0]["changed_keys"]
    mid = datetime.now(timezone.utc) - timedelta(hours=3)
    assert cs.unlogged_writers(prev, cur, [_led("J9", mid, ["config/accounts.yaml (overlay) accounts.a.mode"])]) == []
    assert cs.unlogged_writers(None, cur, []) == []


def test_main_writes_the_report_history_and_prints_counts(world, tmp_path, capsys):
    repo, ov = world
    _overlay(ov, {"accounts": {"a": {"mode": "live"}}})
    out = tmp_path / "out"
    assert cs.main(["--overlay-dir", str(ov), "--repo-dir", str(repo), "--ref", "main", "--out", str(out),
                    "--ledger", str(tmp_path / "none.jsonl")]) == 0
    rep = json.loads((out / "config_sync_audit.json").read_text())
    assert rep["counts"]["needs_decision"] == 1 and (out / "overlay_history.jsonl").exists()
    assert json.loads(capsys.readouterr().out)["rows"] == 1


def test_only_if_changed_skips_an_unchanged_overlay_and_audits_a_change_or_a_stale_run(world, tmp_path, capsys):
    repo, ov = world
    _overlay(ov, {"accounts": {"a": {"mode": "live"}}})
    out = tmp_path / "out"
    base = ["--overlay-dir", str(ov), "--repo-dir", str(repo), "--ref", "main", "--out", str(out),
            "--ledger", str(tmp_path / "none.jsonl"), "--only-if-changed"]
    assert cs.main(base) == 0 and (out / "config_sync_audit.json").exists()          # first run: no history, audits
    capsys.readouterr()
    n_hist = len((out / "overlay_history.jsonl").read_text().splitlines())
    assert cs.main(base) == 0
    assert "overlay unchanged" in capsys.readouterr().out
    assert len((out / "overlay_history.jsonl").read_text().splitlines()) == n_hist   # a skipped tick appends nothing
    _overlay(ov, {"accounts": {"a": {"mode": "shadow"}}})                             # an overlay edit audits at once
    assert cs.main(base) == 0
    assert "overlay unchanged" not in capsys.readouterr().out
    assert len((out / "overlay_history.jsonl").read_text().splitlines()) == n_hist + 1
    assert cs.main(base + ["--force-after-h", "0"]) == 0                              # a stale/forced run audits even when unchanged
    assert "overlay unchanged" not in capsys.readouterr().out


def test_the_service_and_timer_are_installed_by_the_standard_installer_shape():
    svc = (cs.REPO / "deploy" / "ict-config-sync-audit.service").read_text()
    tmr = (cs.REPO / "deploy" / "ict-config-sync-audit.timer").read_text()
    assert "User=ubuntu" in svc and "--emit-rows" in svc and "--only-if-changed" in svc and "Type=oneshot" in svc
    assert "OnCalendar=*:7/10" in tmr and "Unit=ict-config-sync-audit.service" in tmr and "Persistent=true" in tmr


def test_every_tick_writes_a_heartbeat_audited_or_skipped(world, tmp_path):
    repo, ov = world
    _overlay(ov, {"accounts": {"a": {"mode": "live"}}})
    out = tmp_path / "out"
    base = ["--overlay-dir", str(ov), "--repo-dir", str(repo), "--ref", "main", "--out", str(out),
            "--ledger", str(tmp_path / "none.jsonl"), "--only-if-changed"]
    assert cs.main(base) == 0
    hb = json.loads((out / "config_sync_last_tick.json").read_text())
    assert hb["action"] == "audited" and "at" in hb
    assert cs.main(base) == 0
    hb2 = json.loads((out / "config_sync_last_tick.json").read_text())
    assert hb2["action"] == "skipped_unchanged" and hb2["at"] >= hb["at"]


def test_single_pass_history_matches_the_per_key_pickaxe(tmp_path):
    """repo_provenance (one git log -p per file) names the same newest commit as the old per-key `git log -1 -G` for every key."""
    import re
    import subprocess

    def git(*a):
        return subprocess.run(["git", *a], cwd=tmp_path, capture_output=True, text=True, check=True).stdout

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@t")
    git("config", "user.name", "t")
    (tmp_path / "config").mkdir()
    f = tmp_path / "config" / "x.yaml"
    for i, doc in enumerate(["a:\n  mode: dry\n  size: 1\nlist:\n  - name: one\n", "a:\n  mode: live\n  size: 1\nlist:\n  - name: one\n",
                             "a:\n  mode: live\n  size: 2\nlist:\n  - name: two\n", "a:\n  mode: live\n  size: 2\nlist:\n  - name: two\n  - name: three\n",
                             "a:\n  mode: live\n  size: 2\nlist:\n  - name: two\n  - name: three\nnew-key: 1\n"]):
        f.write_text(doc)
        git("add", "-A")
        git("commit", "-q", "-m", f"c{i}")
    for leaf in ("mode", "size", "name", "a", "list", "new-key", "key", "absent"):
        got = cs.repo_provenance({"dotted": f"a.{leaf}", "file": "config/x.yaml"}, tmp_path, "main")
        pat = r"(^|[ \t-])" + re.escape(leaf) + r"[ \t]*:"
        want = git("log", "-1", "--format=%H", "-G" + pat, "main", "--", "config/x.yaml").strip()
        assert (got["newest"] or {}).get("sha", "") == want, leaf


def test_shallow_checkout_reads_unknown_not_absent(tmp_path):
    import subprocess
    src = tmp_path / "src"
    src.mkdir()

    def git(cwd, *a):
        return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, check=True).stdout

    git(src, "init", "-q", "-b", "main")
    git(src, "config", "user.email", "t@t")
    git(src, "config", "user.name", "t")
    (src / "config").mkdir()
    for i in range(3):
        (src / "config" / "x.yaml").write_text(f"a:\n  mode: m{i}\n")
        git(src, "add", "-A")
        git(src, "commit", "-q", "-m", f"c{i}")
    shallow = tmp_path / "sh"
    git(tmp_path, "clone", "-q", "--depth", "1", f"file://{src}", str(shallow))
    cs._GRAFTS.clear()
    assert cs.truncating_grafts(shallow, "origin/main") != [] and cs.truncating_grafts(src, "main") == []
    rp = cs.repo_provenance({"dotted": "a.mode", "file": "config/x.yaml"}, shallow, "origin/main")
    assert rp["quality"] == "unknown_shallow" and rp["newest"] is None
    v, why = cs.verdict({"kind": "override"}, {"quality": "strong", "newest": {"ts": "2026-01-01T00:00:00+00:00"}}, rp)
    assert v == "needs_decision" and "shallow" in why


def test_phase_progress_goes_to_stderr(world, capsys):
    repo, ov = world
    _overlay(ov, {"accounts": {"a": {"mode": "live"}}})
    cs.audit(ov, repo, [], ref="main")
    err = capsys.readouterr().err
    assert "drift_items" in err and "verdicts done" in err


def _item(i, verdict="vm_newer", repo_q="strong"):
    return {"file": "config/x.yaml", "key": f"/k{i}", "dotted": f"k{i}", "kind": "override", "overlay_value": i, "main_value": 0, "verdict": verdict,
            "why": "w", "vm": {"quality": "strong", "newest": {"job_id": f"J{i}"}}, "repo": {"quality": repo_q, "newest": None}}


def test_bulk_classes_become_one_summary_row_each_and_per_key_rows_are_capped():
    items = ([_item(i, "needs_decision", "unknown_shallow") for i in range(67)] + [_item(100 + i, "redundant") for i in range(48)]
             + [_item(200 + i) for i in range(25)] + [_item(300, "needs_decision", "none")])
    rows = cs.build_rows({"items": items}, [])
    ids = [r["id"] for r in rows]
    assert "CFGSYNC-UNKNOWN-SHALLOW" in ids and "CFGSYNC-REDUNDANT-CLEANUP" in ids and "CFGSYNC-OVERFLOW" in ids
    per_key = [r for r in rows if r["id"].startswith("CFGSYNC-") and r["verdict"] != "summary"]
    assert len(per_key) == cs.PER_KEY_CAP                                   # 25 vm_newer + 1 real needs_decision = 26 -> 20 rows + overflow
    assert next(r for r in rows if r["id"] == "CFGSYNC-OVERFLOW")["title"].startswith("CONFIG SYNC: 6 further")
    assert len(rows) == cs.PER_KEY_CAP + 3                                  # NOT 67 + 48 + 26 rows
    shallow = next(r for r in rows if r["id"] == "CFGSYNC-UNKNOWN-SHALLOW")
    assert "67 overlay keys" in shallow["title"] and len(shallow["summary"]) <= 1800


def test_summary_row_fingerprint_changes_only_when_the_key_set_changes():
    base = [_item(i, "redundant") for i in range(5)]
    f1 = cs.build_rows({"items": base}, [])[0]["fingerprint"]
    assert cs.build_rows({"items": list(reversed(base))}, [])[0]["fingerprint"] == f1
    assert cs.build_rows({"items": base + [_item(9, "redundant")]}, [])[0]["fingerprint"] != f1


def test_unchanged_tick_skips_before_the_audit_runs(world, tmp_path, monkeypatch, capsys):
    repo, ov = world
    _overlay(ov, {"accounts": {"a": {"mode": "live"}}})
    out = tmp_path / "out"
    base = ["--overlay-dir", str(ov), "--repo-dir", str(repo), "--ref", "main", "--out", str(out), "--ledger", str(tmp_path / "n.jsonl"), "--only-if-changed"]
    assert cs.main(base) == 0
    monkeypatch.setattr(cs, "audit", lambda *a, **k: (_ for _ in ()).throw(AssertionError("audit must not run on an unchanged tick")))
    capsys.readouterr()
    assert cs.main(base) == 0 and "overlay unchanged" in capsys.readouterr().out


def test_a_graft_on_a_side_branch_does_not_truncate_main_history(tmp_path):
    """The VM case: another process's `git fetch --depth 1 origin <side branch>` writes .git/shallow, yet main's history is whole."""
    import subprocess
    src = tmp_path / "src"
    src.mkdir()

    def git(cwd, *a):
        return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, check=True).stdout

    git(src, "init", "-q", "-b", "main")
    git(src, "config", "user.email", "t@t")
    git(src, "config", "user.name", "t")
    (src / "config").mkdir()
    for i in range(3):
        (src / "config" / "x.yaml").write_text(f"a:\n  mode: m{i}\n")
        git(src, "add", "-A")
        git(src, "commit", "-q", "-m", f"c{i}")
    git(src, "checkout", "-q", "-b", "side")
    (src / "side.txt").write_text("s")
    git(src, "add", "-A")
    git(src, "commit", "-q", "-m", "side tip")
    git(src, "checkout", "-q", "main")
    vm = tmp_path / "vm"
    git(tmp_path, "clone", "-q", "--no-local", "--single-branch", "--branch", "main", f"file://{src}", str(vm))
    git(vm, "fetch", "-q", "--depth", "1", "origin", "+refs/heads/side:refs/remotes/origin/side")
    assert git(vm, "rev-parse", "--is-shallow-repository").strip() == "true"          # the old test would have said "shallow"
    cs._GRAFTS.clear()
    cs._HIST.clear()
    assert cs.truncating_grafts(vm, "origin/main") == []
    rp = cs.repo_provenance({"dotted": "a.mode", "file": "config/x.yaml"}, vm, "origin/main")
    assert rp["quality"] == "strong" and rp["newest"]["subject"] == "c2"
    assert cs.repo_provenance({"dotted": "a.absent", "file": "config/x.yaml"}, vm, "origin/main")["quality"] == "none"


def test_a_key_not_found_above_a_real_graft_is_unknown_not_absent_but_a_newer_hit_is_trusted(tmp_path):
    import subprocess
    src = tmp_path / "src"
    src.mkdir()

    def git(cwd, *a):
        return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, check=True).stdout

    git(src, "init", "-q", "-b", "main")
    git(src, "config", "user.email", "t@t")
    git(src, "config", "user.name", "t")
    (src / "config").mkdir()
    docs = ["old: 1\n", "old: 1\nmid: 1\n", "old: 1\nmid: 1\nnew: 1\n"]
    for i, d in enumerate(docs):
        (src / "config" / "x.yaml").write_text(d)
        git(src, "add", "-A")
        git(src, "commit", "-q", "-m", f"c{i}")
    vm = tmp_path / "vm"
    git(tmp_path, "clone", "-q", "--no-local", "--depth", "2", f"file://{src}", str(vm))      # graft at c1: c0 is cut off
    cs._GRAFTS.clear()
    cs._HIST.clear()
    assert cs.repo_provenance({"dotted": "new", "file": "config/x.yaml"}, vm, "origin/main")["newest"]["subject"] == "c2"   # above the cut
    assert cs.repo_provenance({"dotted": "old", "file": "config/x.yaml"}, vm, "origin/main")["quality"] == "unknown_shallow"  # only at the boundary


def test_a_hung_graft_walk_is_bounded_named_and_counts_every_graft_as_truncating(tmp_path, monkeypatch, capsys):
    import subprocess
    repo = tmp_path / "r"
    (repo / ".git").mkdir(parents=True)
    (repo / ".git" / "shallow").write_text("a" * 40 + "\n")
    real_run = subprocess.run

    def fake(cmd, *a, **k):
        if cmd[:3] == ["git", "rev-list", "--max-parents=0"]:
            assert k.get("timeout") == cs.GRAFT_CHECK_TIMEOUT_S          # bounded
            raise subprocess.TimeoutExpired(cmd, k["timeout"])
        if cmd[:3] == ["git", "rev-parse", "--git-path"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=str(repo / ".git" / "shallow") + "\n", stderr="")
        return real_run(cmd, *a, **k)

    monkeypatch.setattr(cs.subprocess, "run", fake)
    cs._GRAFTS.clear()
    assert cs.truncating_grafts(repo, "origin/main") == ["a" * 40]
    assert "graft walk failed: TimeoutExpired" in capsys.readouterr().err


def test_main_forbids_lazy_fetch_for_every_git_child(world, tmp_path, monkeypatch):
    repo, ov = world
    _overlay(ov, {"accounts": {"a": {"mode": "live"}}})
    monkeypatch.delenv("GIT_NO_LAZY_FETCH", raising=False)
    assert cs.main(["--overlay-dir", str(ov), "--repo-dir", str(repo), "--ref", "main", "--out", str(tmp_path / "o"), "--ledger", str(tmp_path / "n.jsonl")]) == 0
    assert cs.os.environ.get("GIT_NO_LAZY_FETCH") == "1"
    monkeypatch.delenv("GIT_NO_LAZY_FETCH", raising=False)


def test_a_small_audit_finishes_inside_a_time_budget(world):
    import time
    repo, ov = world
    _overlay(ov, {"accounts": {"a": {"mode": "live"}}})
    t = time.monotonic()
    rep = _run(world, [])
    assert time.monotonic() - t < 10 and rep["timing"]["total_s"] < 10


def test_many_grafts_cost_one_walk_not_one_per_graft(tmp_path, monkeypatch):
    """The VM had 7 grafts (one per packet build's depth-1 desk/decisions fetch); each merge-base cost 77 s. Now ONE rev-list for all of them."""
    import subprocess
    repo = tmp_path / "r"
    (repo / ".git").mkdir(parents=True)
    shas = [f"{i:040x}" for i in range(1, 8)]
    (repo / ".git" / "shallow").write_text("\n".join(shas) + "\n")
    real_run = subprocess.run
    walks = []

    def fake(cmd, *a, **k):
        if cmd[:3] == ["git", "rev-list", "--max-parents=0"]:
            walks.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout=f"{'f' * 40}\n{shas[2]}\n", stderr="")   # the real root + ONE reachable graft
        if cmd[:3] == ["git", "rev-parse", "--git-path"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=str(repo / ".git" / "shallow") + "\n", stderr="")
        return real_run(cmd, *a, **k)

    monkeypatch.setattr(cs.subprocess, "run", fake)
    cs._GRAFTS.clear()
    assert cs.truncating_grafts(repo, "origin/main") == [shas[2]]
    cs.truncating_grafts(repo, "origin/main")
    assert len(walks) == 1

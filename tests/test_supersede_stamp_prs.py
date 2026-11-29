"""RQ-STAMP-CONFLICT-FIXPATH: a new stamp PR carries the max stamp per unit and closes the older ones it covers."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "research"))
import dispatch_queue as dq
import supersede_stamp_prs as ssp

A, B = "RQ-20300101-001", "RQ-20300101-002"
P = dq.STAMP_BRANCH_PREFIX


def _patch(ts):
    return f"@@ -1,2 +1,3 @@\n id: x\n+last_dispatched_at: '{ts}'\n"


def _api(pulls, files):
    def api(path):
        if path.startswith("repos/{owner}/{repo}/pulls?"):
            return pulls
        num = int(path.split("/pulls/")[1].split("/")[0])
        return files.get(num)
    return api


def _unit(d, uid, stamp):
    (d / f"{uid}.yaml").write_text(f"id: {uid}\nquestion: q\n" + (f"last_dispatched_at: '{stamp}'\n" if stamp else "last_dispatched_at: null\n"))


def _pr(n):
    return {"number": n, "head": {"ref": f"{P}-{n}-1"}}


def _f(uid, ts):
    return {"filename": f"research/queue/{uid}.yaml", "patch": _patch(ts)}


def test_carry_writes_the_max_stamp_across_open_prs_and_keeps_newer_tree_stamps(tmp_path):
    _unit(tmp_path, A, "2030-01-01T10:00:00+00:00")   # this run's stamp, older than PR 2's
    _unit(tmp_path, B, "2030-01-01T12:00:00+00:00")   # this run's stamp, newer than every PR's
    prs = ssp.list_open_stamp_prs(_api([_pr(1), _pr(2)], {
        1: [_f(A, "2030-01-01T09:00:00+00:00"), _f(B, "2030-01-01T09:30:00+00:00")],
        2: [_f(A, "2030-01-01T11:00:00+00:00")]}))
    assert ssp.max_stamps(prs) == {A: (dq._parse_ts("2030-01-01T11:00:00+00:00"), 2),
                                   B: (dq._parse_ts("2030-01-01T09:30:00+00:00"), 1)}
    assert ssp.carry(tmp_path, prs) == {A: "2030-01-01T11:00:00+00:00"}
    assert "2030-01-01T11:00:00" in (tmp_path / f"{A}.yaml").read_text()
    assert "2030-01-01T12:00:00" in (tmp_path / f"{B}.yaml").read_text()


def test_carry_never_overwrites_a_rearmed_null_with_an_old_stamp(tmp_path):
    (tmp_path / f"{A}.yaml").write_text(f"id: {A}\nlast_dispatched_at: null   # re-armed 2030-01-02\n")
    prs = ssp.list_open_stamp_prs(_api([_pr(1)], {1: [_f(A, "2030-01-01T09:00:00+00:00")]}))
    assert ssp.carry(tmp_path, prs) == {}
    assert "null" in (tmp_path / f"{A}.yaml").read_text()


def test_close_list_is_only_older_fully_covered_queue_only_readable_prs(tmp_path):
    _unit(tmp_path, A, "2030-01-01T11:00:00+00:00")
    _unit(tmp_path, B, "2030-01-01T09:00:00+00:00")
    files = {
        1: [_f(A, "2030-01-01T10:00:00+00:00")],                                   # covered -> close
        2: [_f(A, "2030-01-01T11:00:00+00:00"), _f(B, "2030-01-01T09:00:00+00:00")],  # equal -> close
        3: [_f(B, "2030-01-01T10:00:00+00:00")],                                   # tree older -> keep
        4: [_f(A, "2030-01-01T10:00:00+00:00"), {"filename": "docs/x.json"}],      # not queue-only -> keep
        5: [{"filename": f"research/queue/{A}.yaml", "patch": ""}],                # unreadable -> keep
        9: [_f(A, "2030-01-01T10:00:00+00:00")],                                   # the new PR itself / newer -> keep
    }
    prs = ssp.list_open_stamp_prs(_api([_pr(n) for n in files], files))
    assert [p["number"] for p in ssp.superseded(tmp_path, prs, 9)] == [1, 2]


def test_a_real_stamp_pr_with_its_own_landing_declarations_is_still_queue_only(tmp_path):
    """MEASURED #29907 (run 46175246292): commit-to-main adds merge-slot, pr-landing and pr-automerge-requests files for
    the PR's own branch. The first version read them as 'not queue-only' and closed nothing."""
    _unit(tmp_path, A, "2030-01-01T11:00:00+00:00")
    slug = "automation-research-queue-stamp-1-1"
    decl = [{"filename": f".github/merge-slots/{slug}.json", "patch": "+{}"},
            {"filename": f".github/pr-landing/{slug}.json", "patch": "+{}"},
            {"filename": f".github/pr-automerge-requests/{slug}.txt", "patch": "+armed"}]
    other = [{"filename": "docs/claude/work/x.json", "patch": "+{}"}]
    files = {1: decl + [_f(A, "2030-01-01T10:00:00+00:00")], 2: other + [_f(A, "2030-01-01T10:00:00+00:00")]}
    prs = ssp.list_open_stamp_prs(_api([_pr(1), _pr(2)], files))
    assert [p["number"] for p in ssp.superseded(tmp_path, prs, 9)] == [1]


def test_a_failed_listing_changes_nothing_and_exits_zero(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ssp, "list_open_stamp_prs", lambda *a, **k: None)
    monkeypatch.setattr(ssp, "_tree_has_stamp_changes", lambda q: True)
    assert ssp.main(["carry", "--queue-dir", str(tmp_path)]) == 0
    assert "could not list" in capsys.readouterr().out
    assert ssp.main(["close", "--queue-dir", str(tmp_path), "--new-pr", "https://x/pull/9"]) == 0


def test_close_failure_is_contained(tmp_path, monkeypatch):
    _unit(tmp_path, A, "2030-01-01T11:00:00+00:00")
    prs = ssp.list_open_stamp_prs(_api([_pr(1), _pr(2)], {1: [_f(A, "2030-01-01T10:00:00+00:00")],
                                                           2: [_f(A, "2030-01-01T10:30:00+00:00")]}))
    monkeypatch.setattr(ssp, "list_open_stamp_prs", lambda *a, **k: prs)
    calls = []
    monkeypatch.setattr(ssp, "_close", lambda n, new, repo: calls.append(n) or False)
    assert ssp.main(["close", "--queue-dir", str(tmp_path), "--new-pr", "https://github.com/o/r/pull/9"]) == 0
    assert calls == [1, 2]


def test_once_unit_with_an_unmerged_dirty_stamp_pr_is_still_pending():
    """The dedupe reads OPEN stamp PRs by branch, whatever their merge state (list API carries none), so a DIRTY stamp
    PR still marks its once-unit dispatched until it is closed or its stamp is on main."""
    pulls = [{**_pr(7), "mergeable_state": "dirty", "mergeable": False}]
    got = dq.pending_stamp_units(_api(pulls, {7: [_f(A, "2030-01-01T10:00:00+00:00")]}))
    assert got == {A: f"PR #7 ({P}-7-1)"}


def test_a_rearmed_stamp_line_with_a_trailing_comment_is_readable():
    """11-28 ~23:15Z: the sanctioned re-arm leaves `last_dispatched_at: 'TS'  # re-armed ...` on the unit; a stamp PR carrying
    that line was 'unreadable' and was never superseded, so the stamp PRs piled up (9 open at 02:24Z)."""
    patch = ("@@ -136,7 +136,7 @@\n-last_dispatched_at: null  # re-armed 2026-11-28 (lane X)\n"
             "+last_dispatched_at: '2026-11-29T00:02:30+00:00'  # re-armed 2026-11-28 (lane X): kernel stayed QUEUED\n"
             " rearmed_at: '2026-11-28T23:15:00+00:00'")
    m = dq._STAMP_PATCH_RE.search(patch)
    assert m and m.group(1) == "2026-11-29T00:02:30+00:00"
    assert dq._parse_ts(m.group(1)) is not None
    # the plain forms still read
    assert dq._STAMP_PATCH_RE.search("+last_dispatched_at: '2026-11-29T00:02:30+00:00'").group(1) == "2026-11-29T00:02:30+00:00"
    assert dq._STAMP_PATCH_RE.search("+last_dispatched_at: 2026-11-29T00:02:30+00:00").group(1) == "2026-11-29T00:02:30+00:00"
    # a removal (null) is still not a stamp
    assert dq._STAMP_PATCH_RE.search("+last_dispatched_at: null") is not None  # parses to 'null', which _parse_ts rejects below
    assert dq._parse_ts("null") is None

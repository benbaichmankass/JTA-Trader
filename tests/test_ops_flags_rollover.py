"""ops-flags rollover (2026-12-03): #17895 hit GitHub's 2500-comment cap and every wake poster went silent.

The guard alerts at 2000 and switches at 2300; it never blocks and never reads an unreadable count as 0.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.research import ops_flags_rollover as r


@pytest.mark.parametrize("n,want", [(0, "none"), (1999, "none"), (2000, "warn"), (2299, "warn"), (2300, "switch"),
                                    (2500, "switch"), (None, "could_not_look")])
def test_decide_boundaries_and_unreadable_is_never_zero(n, want):
    assert r.decide(n) == want


def _cfg(tmp_path: Path, pr: int = 100) -> Path:
    p = tmp_path / "w.yaml"
    p.write_text(f'ops_flags:\n  title: "ops-flags (do not merge)"\n  pr_number: {pr}   # keep this comment\n  branch: "x"\n')
    return p


class FakeApi:
    def __init__(self, comments, open_prs=(), marker_pages=None, fail=()):
        self.comments, self.open_prs, self.calls, self.fail = comments, list(open_prs), [], set(fail)
        self.marker_pages = marker_pages or []

    def __call__(self, method, path, body):
        self.calls.append((method, path, body))
        if any(f in path for f in self.fail):
            return False, "boom"
        if method == "GET" and "/issues/" in path and path.endswith(("/100", "/200")):
            return True, {"comments": self.comments}
        if method == "GET" and "/comments" in path:
            return True, self.marker_pages
        if method == "GET" and "/pulls?state=open" in path:
            return True, self.open_prs
        if method == "POST" and path.endswith("/pulls"):
            return True, {"number": 555}
        return True, {}


def _sh_ok(cmds):
    def sh(cmd):
        cmds.append(cmd)
        return 0, ""
    return sh


def test_below_warn_does_nothing(tmp_path):
    api = FakeApi(1500)
    rec = r.run(api, _sh_ok([]), "o/r", "20261203", _cfg(tmp_path))
    assert rec["action"] == "none" and not rec["changed"]
    assert all(c[0] == "GET" for c in api.calls)


def test_warn_posts_once_and_dedupes_by_marker(tmp_path):
    api = FakeApi(2100)
    r.run(api, _sh_ok([]), "o/r", "20261203", _cfg(tmp_path))
    assert [c for c in api.calls if c[0] == "POST"], "first warn must post"
    api2 = FakeApi(2100, marker_pages=[{"body": f"x <!-- {r.WARN_MARKER} -->"}])
    r.run(api2, _sh_ok([]), "o/r", "20261203", _cfg(tmp_path))
    assert not [c for c in api2.calls if c[0] == "POST"], "marker already present: no second warn"


def test_switch_creates_successor_retitles_old_and_rewrites_one_line(tmp_path):
    cfgp, cmds = _cfg(tmp_path), []
    api = FakeApi(2300)
    rec = r.run(api, _sh_ok(cmds), "o/r", "20261203", cfgp, tmp_path)
    assert (tmp_path / ".github" / "pr-landing" / "ops-flags-20261203.json").exists()
    assert rec["action"] == "switch" and rec["successor"] == 555 and rec["changed"] and rec["retitled_old"]
    assert "pr_number: 555   # keep this comment" in cfgp.read_text()
    patch = [c for c in api.calls if c[0] == "PATCH"][0]
    assert patch[1].endswith("/pulls/100") and "replaced by #555" in patch[2]["title"]
    assert any(c[:3] == ["git", "switch", "-c"] for c in cmds) and cmds[-1] == ["git", "switch", "-"]
    created = [c for c in api.calls if c[0] == "POST" and c[1].endswith("/pulls")][0][2]
    assert created["title"] == "ops-flags (do not merge)" and created["draft"] is True


def test_switch_is_idempotent_when_a_successor_already_exists(tmp_path):
    cfgp, cmds = _cfg(tmp_path), []
    api = FakeApi(2400, open_prs=[{"number": 777, "title": "ops-flags (do not merge)"},
                                  {"number": 50, "title": "ops-flags (do not merge)"}])
    rec = r.run(api, _sh_ok(cmds), "o/r", "20261203", cfgp, tmp_path)
    assert rec["successor"] == 777 and not cmds, "no second branch/PR when a higher-numbered one exists"
    assert "pr_number: 777" in cfgp.read_text()


def test_failed_successor_creation_never_touches_the_config_or_old_title(tmp_path):
    cfgp = _cfg(tmp_path)
    api = FakeApi(2300)
    rec = r.run(api, lambda cmd: (1, "push refused"), "o/r", "20261203", cfgp, tmp_path)
    assert rec["action"] == "switch_failed"
    assert "pr_number: 100" in cfgp.read_text()
    assert not [c for c in api.calls if c[0] == "PATCH"]


def test_unreadable_count_is_could_not_look_not_zero(tmp_path):
    api = FakeApi(0, fail=("/issues/100",))
    rec = r.run(api, _sh_ok([]), "o/r", "20261203", _cfg(tmp_path))
    assert rec["action"] == "could_not_look" and rec["comments"] is None


def test_write_pr_number_needs_exactly_one_line(tmp_path):
    p = tmp_path / "x.yaml"
    p.write_text("a: 1\n")
    with pytest.raises(RuntimeError):
        r.write_pr_number(5, p)


def test_the_real_config_has_a_readable_pr_number():
    assert int(r.read_cfg()["pr_number"]) > 0
    json.dumps(r.RETIRED_TITLE)

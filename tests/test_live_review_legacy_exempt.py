"""Known-legacy exemption for the live-review FULL check (reviews.jsonl is append-only; old rows are not rewritten).

An entry in comms/live_review/legacy_exempt.json exempts ONLY the exact finding text listed for that review_id.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "ci"))
import check_live_review_records as m  # noqa: E402


def _bad_row():
    row = copy.deepcopy(m.GOOD_REVIEW)
    row["order_package_id"] = "pkg-other"   # review_id no longer ends with its order_package_id (a grandfathered class)
    return row


def _write(tmp_path, rows):
    rv, oc = tmp_path / "reviews.jsonl", tmp_path / "outcomes.jsonl"
    rv.write_text("".join(json.dumps(r) + "\n" for r in rows))
    oc.write_text("")
    return rv, oc


def _msgs(rv, oc, **kw):
    return m.findings(reviews=rv, outcomes=oc, **kw)


def test_the_real_exemption_file_is_wellformed_and_names_exact_texts():
    legacy = m.load_legacy()
    assert legacy, "comms/live_review/legacy_exempt.json must list the grandfathered rows"
    for rid, texts in legacy.items():
        assert rid.startswith("LR-") and texts and all(isinstance(t, str) and t for t in texts)


def test_an_exempt_finding_is_dropped_and_counted_but_another_finding_on_the_row_still_fails(tmp_path):
    row = _bad_row()
    rv, oc = _write(tmp_path, [row])
    base = _msgs(rv, oc)
    assert base, "the fixture row must fail without an exemption"
    texts = {b.split(": ", 1)[1] for b in base}
    used: list[str] = []
    assert _msgs(rv, oc, legacy={row["review_id"]: texts}, legacy_used=used) == []
    assert len(used) == len(base)
    # a text that is not EXACTLY the recorded one exempts nothing
    some = next(iter(texts))
    left = _msgs(rv, oc, legacy={row["review_id"]: {some + " "}})
    assert len(left) == len(base)
    # exempting only part of the findings leaves the rest red
    if len(texts) > 1:
        assert len(_msgs(rv, oc, legacy={row["review_id"]: {some}})) == len(base) - 1
    # another finding appearing later on the same exempt row is NOT exempt
    row2 = copy.deepcopy(row)
    row2["mechanics"] = {"verdict": "nonsense"}
    rv2, oc2 = _write(tmp_path / "again" if (tmp_path / "again").mkdir() is None else tmp_path, [row2])
    assert len(_msgs(rv2, oc2, legacy={row["review_id"]: texts})) >= 1


def test_the_exemption_is_per_review_id_not_global(tmp_path):
    row = _bad_row()
    other = copy.deepcopy(row)
    other["review_id"] = "LR-20261025T1405Z-pkg-1"
    other["order_package_id"] = "pkg-other"
    rv, oc = _write(tmp_path, [row, other])
    texts = {b.split(": ", 1)[1] for b in _msgs(rv, oc)}
    left = _msgs(rv, oc, legacy={row["review_id"]: texts})
    assert left and all(":2:" in x for x in left)  # only line 2 (the non-exempt row) stays red


def test_missing_exemption_file_means_no_exemptions(tmp_path):
    assert m.load_legacy(tmp_path / "nope.json") == {}

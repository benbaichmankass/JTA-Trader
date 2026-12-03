"""MANDATES-OVERLAY-FROZEN-LIST: warn when an overlay LIST replaces a main list and hides entries main has (it hid every mandate granted on
main after 2026-12-02 23:35Z: overlay lists REPLACE)."""

import yaml

from src.config import config_overlay as co

MAIN = """
mandates:
  - {id: MD-A, v: 1}
  - {id: MD-B, v: 1}
  - {id: MD-C, v: 1}
other: [1, 2, 3]
nested:
  rows:
    - {id: r1}
    - {id: r2}
scalar: 1
"""


def test_a_whole_list_that_lacks_main_ids_is_flagged_by_id():
    ov = yaml.safe_load("mandates:\n  - {id: MD-A, v: 9}\n  - {id: MD-B, v: 1}\n")
    h = co.list_hides(yaml.safe_load(MAIN), ov)
    assert [(x["path"], x["hidden"], x["base_n"], x["overlay_n"]) for x in h] == [("/mandates", ["id=MD-C"], 3, 2)]


def test_value_lists_nested_lists_and_supersets():
    main = yaml.safe_load(MAIN)
    assert co.list_hides(main, {"other": [1, 2]})[0]["hidden"] == ["3"]
    assert co.list_hides(main, {"nested": {"rows": [{"id": "r1"}]}})[0]["path"] == "/nested/rows"
    assert co.list_hides(main, {"other": [1, 2, 3, 4]}) == []                       # a superset hides nothing
    assert co.list_hides(main, {"scalar": 2}) == []


def test_an_explicit_list_patch_is_not_flagged():
    main = yaml.safe_load(MAIN)
    assert co.list_hides(main, {"mandates": {"__append__": [{"id": "MD-D"}]}}) == []
    assert co.list_hides(main, {"other": {"__remove__": [3]}}) == []


def test_merge_texts_reports_hides_and_still_applies_the_overlay():
    text, rep = co.merge_texts(MAIN, "mandates:\n  - {id: MD-A}\n", "config/mandates.yaml")
    assert rep["hides"][0]["hidden"] == ["id=MD-B", "id=MD-C"]
    assert [m["id"] for m in yaml.safe_load(text)["mandates"]] == ["MD-A"]          # warning, not a gate: the overlay still applies


def _apply(tmp_path, overlay_text, alerts):
    repo = tmp_path / "repo"
    (repo / "config").mkdir(parents=True, exist_ok=True)
    (repo / "config/mandates.yaml").write_text(MAIN)
    ovd = tmp_path / "overlay"
    (ovd / "config").mkdir(parents=True, exist_ok=True)
    (ovd / "config/mandates.yaml").write_text(overlay_text)
    return co.apply_overlay_dir(ovd, repo, main_text_fn=lambda r, rel: MAIN, alert_fn=lambda k, rel, msg: alerts.append((k, rel, msg)))


def test_one_alert_per_hidden_set_and_none_when_unchanged(tmp_path):
    alerts = []
    rep = _apply(tmp_path, "mandates:\n  - {id: MD-A}\n", alerts)
    e = rep["files"]["config/mandates.yaml"]
    assert e["hides"][0]["hidden_count"] == 2 and e["hides_count"] == 1
    assert [a[0] for a in alerts] == ["config_overlay_hides_main_entries"] and "MD-B" in alerts[0][2] and "__append__" in alerts[0][2]
    _apply(tmp_path, "mandates:\n  - {id: MD-A}\n", alerts)                          # same overlay, same report on disk: no second alert
    assert len(alerts) == 1
    _apply(tmp_path, "mandates:\n  - {id: MD-A}\n  - {id: MD-B}\n", alerts)           # the hidden set changed: one more
    assert len(alerts) == 2


def test_an_overlay_that_hides_nothing_raises_no_alert(tmp_path):
    alerts = []
    _apply(tmp_path, "mandates:\n  - {id: MD-A}\n  - {id: MD-B}\n  - {id: MD-C}\n", alerts)
    _apply(tmp_path, "scalar: 2\n", alerts)
    assert alerts == []

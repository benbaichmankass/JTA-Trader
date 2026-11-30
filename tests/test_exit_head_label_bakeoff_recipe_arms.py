"""Recipe / calibration arms (ML-PRIMARY 2026-11-30): default-unchanged, champion path untouched, arms train and predict."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "research"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "ml"))
import exit_head_label_bakeoff as B  # noqa: E402

pytest.importorskip("lightgbm")
pytest.importorskip("sklearn")
import train_exit_head as teh  # noqa: E402


def _rows(n=600, seed=3):
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        r = {f: float(rng.normal()) for f in teh.FEATURES}
        r["bar_t"] = 1_600_000_000 + i * 3600
        r[B.CHAMPION] = int(r[teh.FEATURES[0]] + 0.5 * rng.normal() > 0)
        out.append(r)
    return out


def test_champion_path_unchanged_and_arms_registered():
    rows = _rows()
    a = B.train_with_features(teh, rows, list(teh.FEATURES))
    b = teh.train_model(rows)
    X, _ = teh.matrix(rows)
    assert np.allclose(a.predict_proba(X), b.predict_proba(X))
    assert B.with_target(rows, "rec_deep") is rows and B.with_target(rows, "cal_isotonic") is rows
    assert B.arm_shape("rec_shallow") == B.SHAPE


def test_recipe_overrides_change_the_model():
    rows = _rows()
    X, _ = teh.matrix(rows)
    champ = B.train_with_features(teh, rows, list(teh.FEATURES), B.CHAMPION)
    shallow = B.train_with_features(teh, rows, list(teh.FEATURES), "rec_shallow")
    assert shallow.get_params()["num_leaves"] == 7 and champ.get_params()["num_leaves"] == 31
    assert not np.allclose(champ.predict_proba(X), shallow.predict_proba(X))


def test_calibrated_arm_predicts_probability_and_one_class_returns_none():
    rows = _rows()
    m = B.train_with_features(teh, rows, list(teh.FEATURES), "cal_isotonic")
    X, _ = teh.matrix(rows[:1])
    p = m.predict_proba(X)[0]
    assert 0.0 <= p[1] <= 1.0 and abs(p[0] + p[1] - 1.0) < 1e-9
    one = [{**r, B.CHAMPION: 1} for r in rows]
    assert B.train_with_features(teh, one, list(teh.FEATURES), "cal_isotonic") is None


def test_unknown_recipe_arm_refused(tmp_path):
    with pytest.raises(SystemExit):
        B.main(["--rows", str(tmp_path / "r.jsonl"), "--json", str(tmp_path / "v.json"), "--recipe-arms", "nope"])


def test_no_statement_is_swallowed_into_a_trailing_comment():
    """Regression: a scripted edit once glued `art = {...}` onto a `# could_not_look` comment line (F821 `art` in CI)."""
    src = Path(B.__file__).read_text(encoding="utf-8").splitlines()
    bad = [ln for ln in src if "# could_not_look" in ln and " art = " in ln]
    assert bad == []

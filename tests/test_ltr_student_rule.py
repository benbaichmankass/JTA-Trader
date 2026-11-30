import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "ops"))
import ltr_student_rule as S  # noqa: E402


def _o(a, m, w=-1.0, st="measured", spec=None):
    return {"action": a, "mean_r": m, "worst_r": w, "state": st, "spec": spec}


def _p(opts, rs="measured"):
    return {"priced_options": {"read_state": rs, "options": opts}}


def test_refuses_unmeasured():
    assert S.decide(_p([_o("hold", 0.1)], rs="insufficient_n"))["action"] == "no_recommendation"
    assert S.decide({})["action"] == "no_recommendation"


def test_best_mean_and_tail_tiebreak():
    assert S.decide(_p([_o("hold", 0.1), _o("tighten", 0.3, spec="atr:1.0")]))["action"] == "tighten"
    assert S.decide(_p([_o("hold", 0.10, -3.0), _o("close", 0.09, -1.0)]))["action"] == "close"
    assert S.decide(_p([_o("hold", 0.10, -3.0), _o("close", 0.09, -2.5)]))["action"] == "hold"
    assert S.decide(_p([_o("hold", 0.1), _o("close", 0.9, st="insufficient_n")]))["action"] == "hold"

"""MACRO-CONSENSUS-FALLBACK: the consensus source chain is stated where the brief is written, and the writer already enforces point in time."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KEYS = ("Bigdata.com", "free sources", "open web", "never invent", "retrieved_at")


def _txt(rel):
    return (ROOT / rel).read_text()


def test_the_routine_prompt_states_the_whole_chain():
    s = _txt("docs/research/desk-macro-samples/ROUTINE-PROMPT-1300Z.md")
    low = s.lower()
    assert "consensus source chain" in low and "falls through" in low or "fall through" in low
    for k in ("BLS", "FRED", "ForexFactory", "WebSearch", "retrieved_at", "NEVER invent"):
        assert k in s
    assert s.index("Bigdata.com") < s.index("FRED") < s.index("WebSearch")        # the chain order


def test_the_skills_and_the_analysis_hint_point_at_the_chain():
    assert "Consensus source chain" in _txt(".claude/skills/trading-desk/SKILL.md")
    assert "Consensus fallback" in _txt(".claude/skills/macro-research/SKILL.md")
    assert "free sources" in _txt("scripts/ops/desk_macro_analysis.py")


def test_the_writer_still_refuses_a_consensus_retrieved_after_judged_at():
    src = _txt("scripts/ops/desk_macro_write.py")
    assert "retrieved_at is after judged_at" in src and "cites its consensus_source" in src

"""twin_corpus_emit: argv shape + a failed symbol never stops the next (self-test is the contract)."""
import importlib.util
from pathlib import Path

_P = Path(__file__).resolve().parents[1] / "scripts" / "research" / "twin_corpus_emit.py"
_s = importlib.util.spec_from_file_location("twin_corpus_emit", _P)
M = importlib.util.module_from_spec(_s)
_s.loader.exec_module(M)


def test_self_test():
    M._self_test()

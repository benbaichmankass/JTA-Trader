"""edge_movement_capture --universe (movement-capture attempt 5): the wide set is the frozen 60-perp ML-entry universe; the default stays the
committed 10 liquid perps; the wide klines file does not overwrite the core one."""
import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "research"))
import edge_movement_capture as M  # noqa: E402


def test_wide_universe_is_the_frozen_60_perp_set_and_core_is_unchanged():
    wide = M.universe_wide()
    assert len(wide) == 60 and "BTCUSDT" in wide and wide == sorted(set(wide))
    assert set(M.UNIVERSE) <= set(wide) and len(M.UNIVERSE) == 10


def test_build_klines_names_a_separate_file_for_the_wide_set():
    sig = inspect.signature(M.build_klines_1h)
    assert sig.parameters["name"].default == "klines_1h.pkl"        # the core default is unchanged
    src = inspect.getsource(M.main)
    assert "klines_1h_wide.pkl" in src and '"--universe"' in src and 'default="core"' in src

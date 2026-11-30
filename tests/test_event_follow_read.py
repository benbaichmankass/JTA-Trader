"""e44a-04 grader: the synthetic arms and (when the committed PPI bars are present) the exact PPI GDX reproduction."""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "scripts" / "research"), str(REPO)]

import event_follow_read as EF  # noqa: E402


def test_self_test():
    EF._self_test()


def test_cli_requires_arguments():
    import pytest
    with pytest.raises(SystemExit):
        EF.main([])


def _csv(path, rows):
    path.write_text("timestamp,open,high,low,close\n" + "".join(f"{t},{c},{c},{c},{c}\n" for t, c in rows))


def test_stitched_bars_dedupe_with_the_last_file_winning_and_the_verdict_carries_a_population(tmp_path):
    import json
    import pandas as pd
    hrs = pd.date_range("2025-01-02 12:00", periods=60, freq="h", tz="UTC")
    older = tmp_path / "older.csv"
    newer = tmp_path / "newer.csv"
    _csv(older, [(str(t), 100.0) for t in hrs[:40]])                              # overlaps newer on hrs[30:40] with a DIFFERENT close
    _csv(newer, [(str(t), 100.0 if i < 31 else 101.0 * (1.02 if i >= 55 else 1.0)) for i, t in enumerate(hrs) if i >= 30])
    b = EF.load_bars(f"{older},{newer}")
    assert len(b) == 60 and b.index.is_monotonic_increasing and not b.index.has_duplicates
    assert b.loc[hrs[35], "close"] == 101.0                                        # the later (committed) file's row wins the overlap
    assert EF.load_bars(str(older)).shape[0] == 40                                 # a single path is unchanged
    ev = tmp_path / "ev.json"
    ev.write_text(json.dumps({"events": [{"t": "2025-01-02T13:20:00Z"}]}))
    out = tmp_path / "out"
    v = EF.run(f"{older},{newer}", ev, 4.0, out)
    assert v["population"] and "hourly bars" in v["population"] and "2 bars file(s)" in v["population"]
    assert json.loads((out / "verdict.json").read_text())["population"] == v["population"]

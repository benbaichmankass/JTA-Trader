#!/usr/bin/env python3
# wiring: research/queue/RQ-20261128-7e69-04.yaml (run.command); tests/test_twin_corpus_emit.py. Row NO-WAIT-HAND-BUILDS (lane INFRA-BUILD-20261128).
"""Config-exact TWIN corpus of one leg on symbols it has never traded in the committed corpus: one ``exit_lever_ablation.py --symbol`` run per symbol.

Why: RQ-20261126-c7e5-01 (the fixed-age tighten on ict_scalp_5m) waits months for post-2026-11-23 BTC trades, because the cuts that chose the
leg were read on every committed ict_scalp_5m trade (dev + holdout). A twin on other symbols is a disjoint population that exists NOW: the
leg's own committed-record argv (``--symbol`` replaces only ``symbols[0]``), the same window, the same cost stack. Each symbol writes
``OUT/<SYMBOL>/arms/A__trades.jsonl`` + ``A__bt.json`` (the shape ``cf_bulk.discover`` + ``cf_bulk.sidecar`` read), so a landed run IS corpus.

A symbol that fails (no candles, geoblock) is recorded in ``twin_manifest.json`` and the loop continues: no pipeline halts itself.

    python3 scripts/research/twin_corpus_emit.py --leg ict_scalp_5m --symbols ADAUSDT,DOGEUSDT --days 1830 --out OUT
    python3 scripts/research/twin_corpus_emit.py --self-test
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO = Path(__file__).resolve().parents[2]
ABL = REPO / "scripts" / "research" / "exit_lever_ablation.py"


def argv_for(leg: str, symbol: str, days: int, out: Path, start: Optional[str] = None, end: Optional[str] = None) -> List[str]:
    """One arm (the leg as declared), graded on its own (stage0): the grade is incidental, the emitted trades are the product."""
    a = [sys.executable, str(ABL), "--leg", leg, "--symbol", symbol, "--arm", "A=", "--days", str(days)]
    if start:
        a += ["--start", start]
    if end:
        a += ["--end", end]
    return a + ["--grade", "stage0", "--baseline", "A", "--delta-r", "0", "--folds", "4", "--fold-majority", "3", "--n-floor", "39",
                "--out", str(out)]


def run(leg: str, symbols: List[str], days: int, out: Path, start: Optional[str], end: Optional[str], runner=subprocess.run) -> Dict[str, Any]:
    out.mkdir(parents=True, exist_ok=True)
    man: Dict[str, Any] = {"leg": leg, "days": days, "start": start, "end": end, "symbols": {}}
    for s in symbols:
        d = out / s
        p = runner(argv_for(leg, s, days, d, start, end), capture_output=True, text=True)
        tr = d / "arms" / "A__trades.jsonl"
        n = sum(1 for _ in tr.open()) if tr.is_file() else 0
        man["symbols"][s] = {"returncode": p.returncode, "trades_rows": n, "read_state": "measured" if n else "no_trades_or_failed",
                             "stderr_tail": (p.stderr or "")[-300:] if not n else ""}
    (out / "twin_manifest.json").write_text(json.dumps(man, indent=1) + "\n")
    (out / "verdict.json").write_text(json.dumps(grade_built(man), indent=1) + "\n")
    return man


def grade_built(man: Dict[str, Any], min_rows: int = 150) -> Dict[str, Any]:
    """RULE-RQ20261128-7E69-04-TWIN-CORPUS-BUILT: BUILT iff n_s >= min_rows on >= 4 of 6 symbols; PARTIAL (indeterminate) on 1-3; FAILED on 0.
    Grades that the corpus was BUILT, never an edge (each symbol's own stage-0 verdict stays in its own verdict.json)."""
    syms = man["symbols"]
    ok = [s for s, v in syms.items() if v["trades_rows"] >= min_rows]
    need = 4 if len(syms) >= 6 else max(1, len(syms) * 2 // 3)
    per = ", ".join("%s=%d" % (s, v["trades_rows"]) for s, v in syms.items())
    verdict = "pass" if len(ok) >= need else ("indeterminate" if ok else "fail")
    return {"verdict": verdict, "read_state": "measured", "n": sum(v["trades_rows"] for v in syms.values()),
            "population": f"{len(syms)} twin symbols of {man.get('leg')}; {len(ok)} reached n_s >= {min_rows} trade rows ({per})",
            "measurement": {"rule": "RULE-RQ20261128-7E69-04-TWIN-CORPUS-BUILT", "min_rows": min_rows, "symbols_ok": ok, "symbols_needed": need}}


def _self_test() -> None:
    import tempfile
    a = argv_for("ict_scalp_5m", "ADAUSDT", 1830, Path("o"), "2021-11-01", None)
    assert a[a.index("--symbol") + 1] == "ADAUSDT" and a[a.index("--leg") + 1] == "ict_scalp_5m" and "--end" not in a, a
    assert a[a.index("--arm") + 1] == "A=" and a[a.index("--grade") + 1] == "stage0" and a[a.index("--start") + 1] == "2021-11-01"

    class P:
        def __init__(self, rc, err=""):
            self.returncode, self.stderr = rc, err

    with tempfile.TemporaryDirectory() as td:
        def fake(argv, **kw):
            sym, o = argv[argv.index("--symbol") + 1], Path(argv[argv.index("--out") + 1])
            if sym == "BADUSDT":
                return P(2, "no candles")
            (o / "arms").mkdir(parents=True)
            (o / "arms" / "A__trades.jsonl").write_text('{"x":1}\n{"x":2}\n')
            return P(0)
        m = run("ict_scalp_5m", ["ADAUSDT", "BADUSDT", "DOGEUSDT"], 10, Path(td), None, None, runner=fake)
        assert m["symbols"]["ADAUSDT"]["trades_rows"] == 2 and m["symbols"]["BADUSDT"]["read_state"] == "no_trades_or_failed"
        assert m["symbols"]["DOGEUSDT"]["read_state"] == "measured"            # a failed symbol never stops the next one
        assert (Path(td) / "twin_manifest.json").is_file()
        v = json.loads((Path(td) / "verdict.json").read_text())
        assert v["verdict"] == "fail" and v["read_state"] == "measured" and v["n"] == 4, v   # 2 rows each < 150: built nothing gradable
    g = grade_built({"leg": "x", "symbols": {f"S{i}": {"trades_rows": 200 if i < 4 else 10} for i in range(6)}})
    assert g["verdict"] == "pass" and len(g["measurement"]["symbols_ok"]) == 4
    assert grade_built({"leg": "x", "symbols": {f"S{i}": {"trades_rows": 200 if i < 2 else 0} for i in range(6)}})["verdict"] == "indeterminate"
    print("twin_corpus_emit self-test OK")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--leg")
    ap.add_argument("--symbols")
    ap.add_argument("--days", type=int, default=1830)
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    if a.self_test:
        _self_test()
        return 0
    if not (a.leg and a.symbols and a.out):
        ap.error("--leg, --symbols and --out are required")
    m = run(a.leg, [s.strip() for s in a.symbols.split(",") if s.strip()], a.days, Path(a.out), a.start, a.end)
    print(json.dumps({s: v["read_state"] for s, v in m["symbols"].items()}, indent=1))
    return 0 if any(v["read_state"] == "measured" for v in m["symbols"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())

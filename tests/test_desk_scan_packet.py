"""DESK-16-SCAN-PACKETS: the scan-packet builder (scripts/ops/desk_scan_packet.py)."""
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("dsp", REPO / "scripts/ops/desk_scan_packet.py")
m = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m)


def test_self_test_passes():
    assert m._self_test() == 0


def _packet(bars, cutoff):
    return m.build_scan_packet(cutoff=cutoff, tf="1h", universe=[{"symbol": "ETHUSDT", "venue": "bybit", "classes": ["paper"]}],
                               candles={"ETHUSDT": bars}, horizons=(4,), lookback=200, system_book=[], desk_book=[],
                               built_at=cutoff)


def test_point_in_time_and_guard_valid():
    t0 = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    bars = m._walk(400, 100.0, 1.0, t0, 3600)
    cut = datetime.fromtimestamp(t0 + 300 * 3600, tz=timezone.utc)
    p = _packet(bars, cut)
    assert m.validate(p) == []
    later = bars[:300] + [dict(b, close=b["close"] * 2) for b in bars[300:]]
    assert m.cdr.packet_sha(_packet(later, cut)) == m.cdr.packet_sha(p)


def test_read_only_no_order_path_imports():
    src = (REPO / "scripts/ops/desk_scan_packet.py").read_text()
    for banned in ("place_order", "multi_account_execute", "set-account-mode", "accounts.yaml\").write", "executor"):
        assert banned not in src


def test_masked_packet_leaks_no_identity():
    t0 = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    p = _packet(m._walk(400, 2500.0, 10.0, t0, 3600), datetime.fromtimestamp(t0 + 300 * 3600, tz=timezone.utc))
    masked, key = m.mask_packet(p)
    blob = json.dumps(masked)
    assert "ETHUSDT" not in blob and "2026-" not in blob and m.validate(masked) == []
    assert key["alias"] == {"ASSET_01": "ETHUSDT"} and key["real_info_cutoff_at"].startswith("2026-")
    assert masked["meta"]["mode"] == "historical_masked"
    assert m.cdr.expected_training(dict(m.cdr.GOOD_ENTRY_DECISION, label_source="historical_masked"))[1] is False


def test_first_trend_read_in_a_fresh_process_is_not_lost_to_a_shadowed_import(tmp_path):
    """scripts/ml/__init__.py exists, so with `scripts` FIRST on sys.path the top-level `ml` package is shadowed and the first
    `src.runtime.regime` import raises inside trend_now(), which swallows it: after the candle reader had been imported, the first packet
    built in a process lost htf_trend for its first symbol and the second did not (found 2026-10-26 by the DESK-18 replay self-check,
    whose packet sha flapped between runs)."""
    import subprocess
    import sys
    bars = m._walk(120, 100.0, 1.0, 1767225600, 3600)
    (tmp_path / "ETHUSDT_1h.csv").write_text("timestamp,open,high,low,close\n" + "".join(
        f"{datetime.fromtimestamp(b['time'], tz=timezone.utc).isoformat()},{b['open']},{b['high']},{b['low']},{b['close']}\n" for b in bars))
    code = ("import sys; sys.path.insert(0, 'scripts/ops'); import desk_scan_packet as d; from pathlib import Path; "
            f"got = d.candles_from_dir(Path({str(tmp_path)!r}), ['ETHUSDT'], '1h')['ETHUSDT']; "
            "print(d.htf_trend(got), d.htf_trend(got))")
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True, timeout=180)
    assert out.returncode == 0, out.stderr[-500:]
    first, second = out.stdout.split()
    assert first == second and first != "None", out.stdout


def test_a_named_symbol_outside_every_pull_list_is_part_of_the_scan():
    """DESK-AREA-COMMODITIES-BUILD-FAILING: a us_etf trigger on XLV (in no account's pull list) gave an EMPTY universe and the guard
    refused the packet; a symbol the caller names with --symbols joins the scan, once, with no account class."""
    have = [{"symbol": "SPY", "venue": "alpaca", "classes": ["paper"]}]
    extra = m.requested_outside_pull_lists(have, ["XLV", "SPY", "XLV", "SMH"])
    assert [u["symbol"] for u in extra] == ["XLV", "SMH"] and all(u["classes"] == [] for u in extra)
    assert m.requested_outside_pull_lists(have, ["SPY"]) == []
    t0 = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp())
    bars = m._walk(400, 100.0, 1.0, t0, 3600)
    cut = datetime.fromtimestamp(t0 + 300 * 3600, tz=timezone.utc)
    p = m.build_scan_packet(cutoff=cut, tf="1h", universe=m.requested_outside_pull_lists([], ["XLV"]), candles={"XLV": bars},
                            horizons=(4,), lookback=200, system_book=[], desk_book=[], built_at=cut)
    assert p["universe"] and m.validate(p) == []                       # not "universe is empty"

"""NET-R-CALLER-PNL-BASIS-SWEEP: net_r_regrade.load_trades must read pnl_basis, or a venue_net row's fees+funding are
subtracted a second time (the ml_entry_live_monitor defect, MEASURED there: -0.409 vs -0.301)."""
import sqlite3

from scripts.research import net_r_regrade as rg
from src.runtime.net_r_label import net_r_for_trade

_ROW = dict(id=1, strategy_name="s", symbol="BTCUSDT", direction="long", entry_price=100.0, stop_loss=99.0,
            position_size=10.0, pnl=-5.0, gross_pnl=None, fee_taker_usd=1.0, fee_maker_usd=0.0, funding_paid_usd=0.5,
            cost_source="broker", contract_value_usd=None, contract_value=None, closed_at="2026-12-01T00:00:00+00:00",
            timestamp="2026-11-30T00:00:00+00:00", status="closed", is_backtest=0)


def _db(tmp_path, basis):
    p = tmp_path / f"j_{basis}.db"
    c = sqlite3.connect(p)
    cols = list(_ROW) + ["pnl_basis"]
    c.execute(f"CREATE TABLE trades ({', '.join(cols)})")
    c.execute(f"INSERT INTO trades VALUES ({','.join('?' * len(cols))})", [*_ROW.values(), basis])
    c.commit()
    c.close()
    return str(p)


def test_a_venue_net_row_keeps_its_costs_counted_once(tmp_path):
    (t,) = rg.load_trades(_db(tmp_path, "venue_net"))
    assert t["pnl_basis"] == "venue_net"
    assert net_r_for_trade(t)["net_pnl_usd"] == -5.0                  # costs already inside the venue figure
    (g,) = rg.load_trades(_db(tmp_path, "gross"))
    assert net_r_for_trade(g)["net_pnl_usd"] == -6.5                  # a gross row still pays fees + funding

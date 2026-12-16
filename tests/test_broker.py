import pathlib
import re
from datetime import datetime, timezone

from goldbot.broker import offset_stats, run, validate_spec
from goldbot.config import Settings
from goldbot.datasource import SymbolSpec, Tick

S = Settings()


def states(items):
    return {i["check"]: i["state"] for i in items}


def test_standard_spec_passes():
    st = states(validate_spec({"contract_size": 100, "volume_min": 0.01, "volume_step": 0.01, "spread": 0.25,
                               "stops_level_usd": 0.5}, S))
    assert st == {"Contract size": "ok", "Lot sizes": "ok", "Spread": "ok", "Minimum stop distance": "ok"}


def test_unusual_spec_warns():
    items = validate_spec({"contract_size": 1, "volume_min": 0.1, "volume_step": 0.1, "spread": 0.6}, S)
    st = states(items)
    assert st["Contract size"] == "warn" and "scaled by 100" in items[0]["detail"]
    assert st["Spread"] == "fail"                               # 2.4x the research spread
    assert states(validate_spec({"contract_size": 100, "volume_min": 0.1, "volume_step": 0.1, "spread": 0.4}, S)) == \
        {"Contract size": "ok", "Lot sizes": "warn", "Spread": "warn"}
    assert states(validate_spec({}, S)) == {"Contract size": "fail", "Lot sizes": "fail", "Spread": "fail"}


def test_offset_needs_samples_and_consistency():
    assert offset_stats([], 1.0)["n"] == 0
    assert offset_stats([2.0, 2.1], 1.0)["consistent"] is False         # too few samples
    c = offset_stats([2.1, 1.9, 2.0, 2.2, 1.8], 1.0)
    assert c["consistent"] and c["median"] == 2.0 and "higher" in c["detail"] and "+2.00" in c["detail"]
    noisy = offset_stats([4.0, -2.0, 3.0, -1.5, 2.5, 3.5], 1.0)
    assert not noisy["consistent"]
    small = offset_stats([0.2, -0.1, 0.3, 0.0, 0.1], 1.0)
    assert small["state"] == "ok" and not small["consistent"]


class Fake:
    def __init__(self, bid):
        self.bid = bid

    def tick(self):
        return Tick(self.bid, self.bid + 0.3, datetime(2026, 12, 16, tzinfo=timezone.utc))

    def symbol_spec(self):
        return SymbolSpec(name="GOLD", digits=2, point=0.01, tick_size=0.01, tick_value=1.0, contract_size=100,
                          volume_min=0.01, volume_max=50, volume_step=0.01, stops_level=50, spread_points=25)


def test_run_is_read_only_and_reports():
    rep = run(Fake(4002.0), Fake(4000.0), S, samples=5, every=0, sleep=lambda _: None)
    assert rep["symbol"]["name"] == "GOLD" and rep["symbol"]["spread"] == 0.25
    assert rep["offset"]["consistent"] and rep["offset"]["median"] == 2.0 and len(rep["samples"]) == 5
    assert "No orders" in rep["note"]


def test_no_order_functions_anywhere():
    """Signals only: no code may call MT5 order or position functions."""
    root = pathlib.Path(__file__).resolve().parents[1]
    banned = re.compile(r"\.(order_send|order_check|positions_get|order_calc_margin|orders_get)\s*\(")
    hits = [f"{p.name}" for p in list((root / "goldbot").glob("*.py")) + list((root / "web").glob("*.js"))
            if banned.search(p.read_text(encoding="utf-8"))]
    assert hits == []

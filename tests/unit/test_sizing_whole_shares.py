"""Alpaca refuses a GTC stop on a fractional position (HTTP 422, measured in the paper account), so a fractional
entry could never get its protective stop (INV-15). With a real broker the sizer therefore rounds DOWN to whole
shares, and rejects a symbol whose single share does not fit — it never rounds up, and never sizes fractionally."""
from datetime import datetime, timezone

import pytest

from packages.common.risk_config import RiskConfig
from packages.schemas.core import Quote
from services.position_sizing.engine import PortfolioContext, PositionSizingEngine, SizingRejected
from tests.unit.helpers import make_proposal, make_stop

NOW = datetime(2026, 8, 11, 15, 0, tzinfo=timezone.utc)


def _size(engine, symbol, entry, stop, equity=670.0):
    quote = Quote(symbol=symbol, ts=NOW, bid=entry - 0.01, ask=entry + 0.01, bid_size=500, ask_size=500)
    ctx = PortfolioContext(equity=equity, settled_cash=equity, existing_exposure={}, theme_exposure={},
                           symbol_themes={})
    return engine.size(make_proposal(symbol), make_stop(entry=entry, stop=stop), quote, ctx, calibrated_confidence=1.0)


def test_default_still_sizes_fractionally():
    sized = _size(PositionSizingEngine(config=RiskConfig()), "AAPL", entry=100.0, stop=98.0)
    assert sized.qty != int(sized.qty)


def test_whole_shares_only_rounds_down_to_an_integer():
    engine = PositionSizingEngine(config=RiskConfig(), whole_shares_only=True)
    sized = _size(engine, "AAPL", entry=10.0, stop=9.5)
    assert sized.qty == int(sized.qty) >= 1
    assert sized.notional == pytest.approx(sized.qty * 10.0)
    assert sized.risk_amount == pytest.approx(sized.qty * 0.5)


def test_whole_shares_only_never_rounds_up_past_the_caps():
    engine = PositionSizingEngine(config=RiskConfig(), whole_shares_only=True)
    sized = _size(engine, "AAPL", entry=10.0, stop=9.5)
    cfg = RiskConfig()
    assert sized.notional <= 670.0 * cfg.max_position_pct + 1e-9


def test_a_symbol_whose_single_share_does_not_fit_is_rejected_not_rounded_up():
    engine = PositionSizingEngine(config=RiskConfig(), whole_shares_only=True)
    with pytest.raises(SizingRejected, match="whole share"):
        _size(engine, "SPY", entry=691.0, stop=680.0)

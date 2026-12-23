"""A NEW account may only start on a broker account that is exactly the account the system believes it has."""
from datetime import datetime, timezone

from packages.broker_adapters.paper import PaperBroker
from packages.common.clock import FrozenClock
from packages.schemas.core import Action, BrokerOrderRequest, OrderType, Quote
from services.reconciliation.engine import fresh_account_problems

CLOCK = FrozenClock(current=datetime(2026, 8, 11, 15, 0, tzinfo=timezone.utc))


def broker(cash=670.0):
    return PaperBroker(quote_fn=lambda s: Quote(symbol=s, ts=CLOCK.now(), bid=99.9, ask=100.1, bid_size=100, ask_size=100), clock=CLOCK, initial_cash=cash)


def test_a_flat_account_with_the_expected_cash_may_start():
    assert fresh_account_problems(broker(670.0), 670.0) == []


def test_a_different_cash_balance_is_refused_with_both_numbers():
    problems = fresh_account_problems(broker(100000.0), 670.0)
    assert [p.kind for p in problems] == ["cash"]
    assert "100000.00" in problems[0].detail and "670.00" in problems[0].detail


def test_leftover_positions_and_open_orders_are_refused():
    b = broker(670.0)
    b.submit_order(BrokerOrderRequest(client_order_id="c1", symbol="AAPL", side=Action.BUY, qty=1.0,
                                      order_type=OrderType.MARKET))
    kinds = {p.kind for p in fresh_account_problems(b, 670.0)}
    assert kinds == {"cash", "position_present"}


def test_a_resting_order_left_over_is_refused():
    b = broker(670.0)
    b.submit_order(BrokerOrderRequest(client_order_id="c2", symbol="AAPL", side=Action.BUY, qty=1.0,
                                      order_type=OrderType.LIMIT, limit_price=50.0))
    kinds = {p.kind for p in fresh_account_problems(b, 670.0)}
    assert "open_order_present" in kinds


def test_a_new_account_is_refused_when_the_first_reconciliation_would_halt_it():
    """Observed 2026-12-22: the broker held 670.32 and --cash was 670.00. The start-up check (1.00 tolerance)
    passed, then the per-session reconciliation (0.05) halted new entries. Both must use the same tolerance."""
    from services.reconciliation.engine import CASH_TOLERANCE, ReconciliationEngine
    assert ReconciliationEngine.__dataclass_fields__["cash_tolerance"].default == CASH_TOLERANCE
    problems = fresh_account_problems(broker(670.32), 670.0)
    assert [p.kind for p in problems] == ["cash"]
    assert "670.32" in problems[0].detail
    assert fresh_account_problems(broker(670.04), 670.0) == []

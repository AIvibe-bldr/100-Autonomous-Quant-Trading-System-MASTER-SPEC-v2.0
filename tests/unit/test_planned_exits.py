"""Exits the plan made before entry (§33) promises besides the stop: sell at the profit target, or when the holding
period is over.  Until this existed a position could only be sold by its stop, so winners were never realized."""
from datetime import date, datetime, timedelta, timezone

from packages.broker_adapters.base import BrokerAck
from packages.broker_adapters.paper import Fault
from packages.common.clock import FrozenClock
from packages.schemas.core import Action, OrderState, OrderType
from services.risk.master_controller import RiskState
from services.loss_control.exit_rules import exit_reason
from services.market_data.universe import UniverseManager, UniverseSymbol
from tests.conftest import SYMBOLS, build_pipeline

START = datetime(2026, 8, 11, 15, tzinfo=timezone.utc)          # a Tuesday, market open


def test_the_rule_sells_at_the_target_or_after_the_holding_period_and_otherwise_holds():
    class Plan:
        profit_target, holding_horizon = 110.0, "1w"
    assert exit_reason(Plan, bid=109.99, sessions_held=4) is None
    assert exit_reason(Plan, bid=110.0, sessions_held=0) == "target"
    assert exit_reason(Plan, bid=100.0, sessions_held=5) == "time"
    assert exit_reason(Plan, bid=None, sessions_held=5) == "time"          # no quote: the date still counts
    Plan.holding_horizon = "someday"                                       # unknown: never guess a date
    assert exit_reason(Plan, bid=100.0, sessions_held=999) is None


def _bought():
    clock = FrozenClock(current=START)
    universe = UniverseManager()
    for s in SYMBOLS:
        universe.add(UniverseSymbol(symbol=s, listed_from=date(2015, 1, 1)))
    p = build_pipeline(clock, universe, initial_cash=670.0)
    p.run_session(clock.now())
    assert p.ledger.positions
    return p, clock


def _live_stops(p, symbol):
    b = p.execution.broker
    return [o for o in b.export_state()["orders"] if o["request"]["symbol"] == symbol
            and o["request"]["order_type"] == OrderType.STOP.value and o["state"] == OrderState.ACKNOWLEDGED.value]


def _set_target(p, symbol, target):
    cid, stop, px, risk = p.open_stops[symbol]
    p.open_stops[symbol] = (cid, stop.model_copy(update={"profit_target": target}), px, risk)


def _next_day(p, clock, days=1):
    p.execution.broker.settle()
    clock.advance(86400 * days)


def test_reaching_the_target_cancels_the_stop_and_sells_the_whole_position():
    p, clock = _bought()
    symbol = sorted(p.ledger.positions)[0]
    qty = p.ledger.positions[symbol].qty
    _set_target(p, symbol, 0.01)
    _next_day(p, clock)
    r = p.run_session(clock.now())
    assert p.ledger.position_qty(symbol) == 0 and symbol not in p.open_stops and not _live_stops(p, symbol)
    assert [(f.side, f.qty) for f in r.fills if f.symbol == symbol] == [(Action.SELL, qty)]   # and not bought back
    assert p.reconciliation.reconcile().consistent and p.risk_controller.state is RiskState.NORMAL
    assert {"symbol": symbol, "why": "target"} in r.planned_exits


def test_after_the_holding_period_everything_bought_then_is_sold():
    p, clock = _bought()
    first = set(p.ledger.positions)
    _next_day(p, clock, 6)                                       # Mon 17 Aug: 4 trading days later
    p.run_session(clock.now())
    held = first & set(p.ledger.positions)
    assert held                                                  # not yet due (those not stopped out)
    _next_day(p, clock)                                          # the 5th trading day
    r = p.run_session(clock.now())
    assert held <= {f.symbol for f in r.fills if f.side is Action.SELL} | _stopped_out(p, held)
    assert p.reconciliation.reconcile().consistent
    for s in p.ledger.positions:
        assert _live_stops(p, s)                                 # whatever is held is still protected


def _stopped_out(p, symbols):
    return {s for s in symbols if not p.ledger.position_qty(s)}


def test_a_refused_sell_leaves_the_stop_in_place():
    p, clock = _bought()
    symbol = sorted(p.ledger.positions)[0]
    _set_target(p, symbol, 0.01)
    _next_day(p, clock)
    real = p.risk_controller.review

    def refuse_market_sells(intent, view, entry_price=None):
        if intent.side is Action.SELL and intent.order_type is OrderType.MARKET:
            intent = intent.model_copy(update={"qty": intent.qty * 1000})   # fails no_short
        return real(intent, view, entry_price)
    p.risk_controller.review = refuse_market_sells
    p.run_session(clock.now())
    assert p.ledger.position_qty(symbol) > 0 and _live_stops(p, symbol)


def test_a_sell_that_does_not_go_through_gets_its_stop_back():
    p, clock = _bought()
    symbol = sorted(p.ledger.positions)[0]
    _set_target(p, symbol, 0.01)
    _next_day(p, clock)
    real = p.execution.broker.submit_order

    def reject_market_sells(req):
        if req.side is Action.SELL and req.order_type is OrderType.MARKET:
            return BrokerAck(client_order_id=req.client_order_id, broker_order_id="", accepted=False, reason="test")
        return real(req)
    p.execution.broker.submit_order = reject_market_sells
    p.run_session(clock.now())
    assert p.ledger.position_qty(symbol) > 0 and _live_stops(p, symbol)


def test_nothing_is_sold_when_the_stop_cannot_be_cancelled():
    p, clock = _bought()
    symbol = sorted(p.ledger.positions)[0]
    qty = p.ledger.positions[symbol].qty
    _set_target(p, symbol, 0.01)
    _next_day(p, clock)
    p.execution.broker.cancel_order = lambda cid: BrokerAck(client_order_id=cid, broker_order_id="",
                                                            accepted=False, reason="test")
    p.run_session(clock.now())
    assert p.ledger.position_qty(symbol) == qty and len(_live_stops(p, symbol)) == 1


def test_the_kill_switch_stops_buying_but_not_a_planned_exit():
    p, clock = _bought()
    symbol = sorted(p.ledger.positions)[0]
    _set_target(p, symbol, 0.01)
    _next_day(p, clock)
    p.execution.entries_blocked = lambda: "operator kill switch"
    p.run_session(clock.now())
    assert p.ledger.position_qty(symbol) == 0


def test_nothing_is_sold_when_ledger_and_broker_disagree():
    p, clock = _bought()
    symbol = sorted(p.ledger.positions)[0]
    qty = p.ledger.positions[symbol].qty
    _set_target(p, symbol, 0.01)
    _next_day(p, clock)
    p.execution.broker._settled_cash += 50.0
    p.run_session(clock.now())
    assert p.ledger.position_qty(symbol) == qty and _live_stops(p, symbol)


def test_a_sell_that_only_part_fills_is_booked_and_the_rest_is_protected_again():
    p, clock = _bought()
    symbol = max(sorted(p.ledger.positions), key=p.ledger.position_qty)
    qty = p.ledger.positions[symbol].qty
    assert qty >= 2
    _set_target(p, symbol, 0.01)
    _next_day(p, clock)
    b = p.execution.broker
    real = b.submit_order

    def half(req):
        if req.side is Action.SELL and req.order_type is OrderType.MARKET:
            b.fault = Fault.PARTIAL_FILL
            try:
                return real(req)
            finally:
                b.fault = Fault.NONE
        return real(req)
    b.submit_order = half
    b.poll_resting_orders = lambda: []          # the remainder does not fill on its own
    p.run_session(clock.now())
    left = p.ledger.position_qty(symbol)
    assert 0 < left < qty
    assert p.reconciliation.reconcile().consistent
    assert sum(o["request"]["qty"] for o in _live_stops(p, symbol)) == left


def test_a_stop_the_broker_refuses_is_not_reported_as_placed():
    clock = FrozenClock(current=START)
    universe = UniverseManager()
    for s in SYMBOLS:
        universe.add(UniverseSymbol(symbol=s, listed_from=date(2015, 1, 1)))
    p = build_pipeline(clock, universe, initial_cash=670.0)
    real = p.execution.broker.submit_order

    def refuse_stops(req):
        if req.order_type is OrderType.STOP:
            return BrokerAck(client_order_id=req.client_order_id, broker_order_id="", accepted=False, reason="test")
        return real(req)
    p.execution.broker.submit_order = refuse_stops
    r = p.run_session(clock.now())
    assert p.ledger.positions and r.protective_stops_placed == 0
    assert any("unprotected" in x for x in r.no_trade_reasons)
    assert p.risk_controller.state is RiskState.HALT_NEW_ENTRIES      # nothing more is bought
    assert len(p.ledger.positions) == 1


def test_a_held_name_is_not_bought_again_because_its_resting_stop_would_block_the_order():
    """Alpaca refuses a buy while our own sell stop for the symbol is open ("potential wash trade"); three of those
    refusals tripped the circuit breaker and halted all new entries."""
    p, clock = _bought()
    held = set(p.ledger.positions)
    real = p.execution.broker.submit_order

    def alpaca_like(req):
        if req.side is Action.BUY and _live_stops(p, req.symbol):
            return BrokerAck(client_order_id=req.client_order_id, broker_order_id="", accepted=False,
                             reason="HTTP 403: potential wash trade detected. use complex orders")
        return real(req)
    p.execution.broker.submit_order = alpaca_like
    _next_day(p, clock)
    r = p.run_session(clock.now())
    assert p.risk_controller.state is RiskState.NORMAL
    assert not any("REJECTED" in x for x in r.no_trade_reasons)
    assert any("already held" in x for x in r.no_trade_reasons)
    assert not [f for f in r.fills if f.side is Action.BUY and f.symbol in held]

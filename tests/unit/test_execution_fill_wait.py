"""A real broker fills a market order a moment AFTER it acknowledges it. The engine must wait (bounded) for the
fill, because the pipeline places the protective stop only when submit() returns FILLED (INV-15). An entry that
has not filled by then is cancelled, never left to fill later unnoticed and unprotected."""
from datetime import datetime, timezone

import pytest

from packages.broker_adapters.base import BrokerAdapter
from packages.common.alerts import AlertSeverity
from packages.common.clock import FrozenClock
from packages.schemas.core import BrokerAck, BrokerOrderStatus, OrderState
from services.risk.master_controller import RiskState
from tests.unit.test_durable_store import _build_execution, _submit

T0 = datetime(2026, 8, 11, 15, 0, tzinfo=timezone.utc)


class SlowBroker:
    """Wraps a simulator: the order is accepted at once but shows as ACKNOWLEDGED for the first `slow_polls` status
    reads. `never_fills` = it stays resting until cancelled; `partial_then_cancel` = it filled a little first."""

    def __init__(self, inner, slow_polls: int, never_fills: bool = False, partial_then_cancel: bool = False):
        self._inner, self._left = inner, slow_polls
        self._never, self._partial, self._cancelled = never_fills, partial_then_cancel, False
        self.cancel_calls = 0

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def get_order_status(self, cid):
        real = self._inner.get_order_status(cid)
        if self._cancelled:
            return BrokerOrderStatus(client_order_id=cid, broker_order_id=real.broker_order_id,
                                     state=OrderState.CANCELLED, filled_qty=0.5 if self._partial else 0.0,
                                     remaining_qty=0.5 if self._partial else 1.0)
        if self._never or self._left > 0:
            self._left -= 1
            return BrokerOrderStatus(client_order_id=cid, broker_order_id=real.broker_order_id,
                                     state=OrderState.ACKNOWLEDGED, filled_qty=0.0, remaining_qty=1.0)
        return real

    def get_order_fills(self, cid):
        if self._never and not self._partial:
            return []
        return self._inner.get_order_fills(cid)

    def cancel_order(self, cid):
        self.cancel_calls += 1
        self._cancelled = True
        return BrokerAck(client_order_id=cid, accepted=True, broker_order_id="b1", reason="")


class Sink:
    def __init__(self):
        self.sent = []

    def send(self, severity, message):
        self.sent.append((severity, message))


def build(slow_polls, **kw):
    clock = FrozenClock(current=T0)
    execution, risk = _build_execution(clock, None)
    execution.broker = SlowBroker(execution.broker, slow_polls, **kw)
    risk.alert_sink = Sink()
    return execution, risk


def test_without_a_wait_a_late_fill_is_missed_by_the_first_poll():
    """Baseline (the simulator case): no waiting is configured, so the state is whatever the first poll says."""
    execution, risk = build(slow_polls=2)
    assert _submit(execution, risk, "slow-0001") is OrderState.ACKNOWLEDGED


def test_a_late_fill_is_waited_for():
    execution, risk = build(slow_polls=3)
    slept = []
    execution.fill_wait_seconds, execution.sleep = 10.0, slept.append
    assert _submit(execution, risk, "slow-0002") is OrderState.FILLED
    assert 1 <= len(slept) <= 4                                        # it did not wait the whole allowance


def test_an_entry_that_never_fills_is_cancelled_and_reported_not_left_resting():
    execution, risk = build(slow_polls=0, never_fills=True)
    execution.fill_wait_seconds, execution.sleep = 3.0, lambda s: None
    state = _submit(execution, risk, "slow-0003")
    assert state is OrderState.CANCELLED
    assert execution.broker.cancel_calls == 1
    assert any(sev is AlertSeverity.WARNING and "slow-0003" in msg for sev, msg in risk.alert_sink.sent)


def test_a_partial_fill_that_is_then_cancelled_halts_entries_and_raises_a_critical_alert():
    """The shares exist at the broker but the books and the protective stop do not: a human must look."""
    execution, risk = build(slow_polls=0, never_fills=True, partial_then_cancel=True)
    execution.fill_wait_seconds, execution.sleep = 3.0, lambda s: None
    _submit(execution, risk, "slow-0004")
    assert risk.state is RiskState.HALT_NEW_ENTRIES
    assert any(sev is AlertSeverity.CRITICAL and "slow-0004" in msg for sev, msg in risk.alert_sink.sent)


def test_a_resting_protective_stop_is_never_waited_for_or_cancelled():
    """A stop rests for the life of the position (INV-15): the wait applies to entries only."""
    from packages.schemas.core import Action, OrderType
    from tests.unit.test_invariants import _paper_intent
    from services.execution.engine import ExecutionEngine

    assert ExecutionEngine._waits_for_fill(OrderType.MARKET) is True
    assert ExecutionEngine._waits_for_fill(OrderType.STOP) is False

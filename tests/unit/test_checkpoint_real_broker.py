"""Resuming against a REAL broker: the broker is not restored (it is the source of truth for its own
account); the ledger/registry are restored and then RECONCILED against it. Any disagreement stops the resume."""
from datetime import date, datetime, timezone

import pytest

from packages.broker_adapters.paper import PaperBroker
from packages.common.clock import FrozenClock
from packages.common.durable_store import DurableCheckpointStore, DurableOrderStore
from packages.common.environment import Environment
from services.checkpoint import CheckpointError, Checkpointer, capture, restore_latest
from services.market_data.service import MarketDataService, MockProvider
from services.market_data.universe import UniverseManager, UniverseSymbol
from tests.conftest import SYMBOLS, build_pipeline

START = datetime(2026, 8, 11, 15, 0, tzinfo=timezone.utc)
_HIDDEN = {"export_state", "restore_state", "settle"}


class RealLikeBroker:
    """Looks like a real broker to the pipeline: it can be asked things, but it exposes no way to export or
    restore its internals (a real broker's state lives at the broker)."""

    def __init__(self, inner: PaperBroker) -> None:
        self._inner = inner

    def __getattr__(self, name):
        if name in _HIDDEN:
            raise AttributeError(name)
        return getattr(self._inner, name)


def make(tmp_path, name, clock, inner):
    universe = UniverseManager()
    for s in SYMBOLS:
        universe.add(UniverseSymbol(symbol=s, listed_from=date(2015, 1, 1)))
    orders = DurableOrderStore(str(tmp_path / f"{name}-orders.db"), Environment.PAPER)
    p = build_pipeline(clock, universe, initial_cash=670.0, order_store=orders, broker=RealLikeBroker(inner))
    store = DurableCheckpointStore(str(tmp_path / f"{name}-ckpt.db"), Environment.PAPER)
    p.checkpointer = Checkpointer(p, store)
    return p, store


def new_inner(clock):
    md = MarketDataService(MockProvider())
    return PaperBroker(quote_fn=lambda s: md.quote(s, clock.now()), clock=clock, initial_cash=670.0)


def day(p, clock, inner, n=1):
    from datetime import timedelta
    for _ in range(n):
        p.checkpointer(f"session_start:{clock.now().date()}")
        p.run_session(clock.now())
        inner.settle()
        p.checkpointer(f"session_end:{clock.now().date()}")
        clock.advance(86400)


def test_a_real_broker_can_be_checkpointed_without_its_internals(tmp_path):
    clock = FrozenClock(current=START)
    inner = new_inner(clock)
    p, store = make(tmp_path, "a", clock, inner)
    state = capture(p)
    assert state["broker"] is None
    assert state["ledger"]["initial_cash"] == 670.0


def test_resume_restores_the_ledger_and_reconciles_it_against_the_live_broker(tmp_path):
    clock = FrozenClock(current=START)
    inner = new_inner(clock)
    p1, _ = make(tmp_path, "b", clock, inner)
    day(p1, clock, inner, 8)
    assert p1.ledger.positions and p1.open_stops                    # there is something to lose
    cash_before, positions_before = p1.ledger.cash, dict(p1.ledger.positions)

    # the process dies; the broker (inner) keeps its account. A new process starts on the same files.
    p2, store2 = make(tmp_path, "b", clock, inner)
    report = restore_latest(p2, store2)
    assert report.lost_orders == []
    assert p2.ledger.cash == pytest.approx(cash_before)
    assert set(p2.ledger.positions) == set(positions_before)
    assert set(p2.open_stops) == set(p1.open_stops)


def test_resume_is_refused_when_the_broker_no_longer_matches_the_books(tmp_path):
    """E.g. a protective stop filled while the runner was down: the broker is flat, the books are not."""
    clock = FrozenClock(current=START)
    inner = new_inner(clock)
    p1, _ = make(tmp_path, "c", clock, inner)
    day(p1, clock, inner, 8)
    assert p1.ledger.positions
    symbol = next(iter(p1.ledger.positions))
    inner.restore_state({**inner.export_state(),
                         "positions": [q for q in inner.export_state()["positions"] if q["symbol"] != symbol]})

    p2, store2 = make(tmp_path, "c", clock, inner)
    with pytest.raises(CheckpointError, match="reconcile"):
        restore_latest(p2, store2)

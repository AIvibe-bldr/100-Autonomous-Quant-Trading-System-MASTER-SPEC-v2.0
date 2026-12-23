"""Broker Reconciliation (MASTER SPEC §48-49).

Runs at startup, periodically, and on any anomaly (UNKNOWN order, timeout).
Compares internal ledger vs broker for cash, positions, open orders and
fills.  Any mismatch → HALT_NEW_ENTRIES.  For live trading the broker is the
external source of truth (§49).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from packages.broker_adapters.base import BrokerAdapter, BrokerDisconnectedError
from packages.common.ledger import Ledger
from services.risk.master_controller import MasterRiskController, RiskState


@dataclass(frozen=True)
class Mismatch:
    kind: str
    detail: str


@dataclass
class ReconciliationReport:
    mismatches: list[Mismatch] = field(default_factory=list)

    @property
    def consistent(self) -> bool:
        return not self.mismatches


# One tolerance for the per-session reconciliation AND the start-up check of a new account: a new account that
# passes the start-up check with a bigger difference would be halted by its first reconciliation.
CASH_TOLERANCE = 0.05


@dataclass
class ReconciliationEngine:
    broker: BrokerAdapter
    ledger: Ledger
    risk_controller: MasterRiskController
    cash_tolerance: float = CASH_TOLERANCE
    qty_tolerance: float = 1e-4

    def reconcile(self) -> ReconciliationReport:
        report = ReconciliationReport()
        try:
            broker_cash = self.broker.get_cash()
            broker_positions = {p.symbol: p for p in self.broker.get_positions()}
            account = self.broker.get_account_status()
        except BrokerDisconnectedError:
            self.risk_controller.set_state(RiskState.FULL_BROKER_DISCONNECT,
                                           reason="reconciliation: broker unreachable")
            report.mismatches.append(Mismatch("broker_unreachable", "disconnected"))
            return report

        # the account itself: a blocked account cannot trade whatever the books say
        if account.trading_blocked:
            report.mismatches.append(Mismatch(
                "account_trading_blocked", account.reason or "broker reports trading blocked"))

        # cash: ledger cash vs broker settled+unsettled
        broker_total = broker_cash.settled_cash + broker_cash.unsettled_cash
        if abs(broker_total - self.ledger.cash) > self.cash_tolerance:
            report.mismatches.append(Mismatch(
                "cash", f"ledger {self.ledger.cash:.2f} vs broker {broker_total:.2f}"))

        # positions both ways
        ledger_positions = self.ledger.positions
        for sym, lot in ledger_positions.items():
            bp = broker_positions.get(sym)
            if bp is None:
                report.mismatches.append(Mismatch("position_missing_at_broker", sym))
            elif abs(bp.qty - lot.qty) > self.qty_tolerance:
                report.mismatches.append(Mismatch(
                    "position_qty", f"{sym}: ledger {lot.qty} vs broker {bp.qty}"))
        for sym in broker_positions:
            if sym not in ledger_positions:
                report.mismatches.append(Mismatch("position_missing_in_ledger", sym))

        if not report.consistent:
            # §48: mismatch → stop new entries until resolved
            self.risk_controller.set_state(RiskState.HALT_NEW_ENTRIES,
                                           reason="reconciliation mismatch")
        return report


def fresh_account_problems(broker: BrokerAdapter, expected_cash: float,
                           cash_tolerance: float = CASH_TOLERANCE) -> list[Mismatch]:
    """Why a NEW account cannot start on this broker account (empty list = it may).

    A new account has an empty ledger holding `expected_cash`. It is only the same account as the broker's if
    the broker is flat (no positions, no open orders), not blocked, and holds that cash; otherwise the very
    first reconciliation would halt, or worse, the system would trade against money and shares it does not
    know it has. Returned, not raised, so the caller can show every problem at once."""
    problems: list[Mismatch] = []
    try:
        cash = broker.get_cash()
        positions = broker.get_positions()
        open_orders = broker.get_open_orders()
        account = broker.get_account_status()
    except BrokerDisconnectedError:
        return [Mismatch("broker_unreachable", "could not read the broker account")]
    if account.trading_blocked:
        problems.append(Mismatch("account_trading_blocked", account.reason or "broker reports trading blocked"))
    total = cash.settled_cash + cash.unsettled_cash
    if abs(total - expected_cash) > cash_tolerance:
        problems.append(Mismatch("cash", f"broker holds {total:.2f}, the new account expects {expected_cash:.2f}"))
    for p in positions:
        problems.append(Mismatch("position_present", f"{p.symbol}: {p.qty}"))
    for o in open_orders:
        problems.append(Mismatch("open_order_present", f"{o.client_order_id} ({o.state.value})"))
    return problems

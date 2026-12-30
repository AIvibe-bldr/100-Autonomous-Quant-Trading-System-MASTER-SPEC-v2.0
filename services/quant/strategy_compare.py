"""Would the current rule have beaten just holding the market?  (research only — never places an order)

Replays daily history through the SAME parts the paper runner uses to choose, size and sell: QuantScanner,
the decision and skeptic models, the ATR stop plan, position sizing, capital allocation and the exit rules.
Only the holding period is varied.

Each simulated session sees bars up to the previous day and trades at that day's open (the live run trades
~15 minutes after it). Differences from live, all of which make this an approximation: no news or earnings
calendar, no live quote-spread gate (a fixed cost stands in for the spread), and dividend/split-adjusted prices.
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timezone
from typing import Optional

from packages.common.risk_config import RiskConfig
from packages.schemas.core import Action, Bar, Quote, TradeProposal, ProposalSource
from services.capital_allocation.engine import CapitalAllocationEngine
from services.decision.models import (CalibrationTracker, DecisionContext, MockDecisionModel, MockSkepticModel,
                                      validate_decision)
from services.loss_control.engine import LossControlEngine, NoStopPlanError
from services.loss_control.exit_rules import HORIZON_TRADING_DAYS, exit_reason
from services.market_data.service import MarketDataService, MarketDataUnavailable
from services.position_sizing.correlation import max_abs_correlation_to_book
from services.position_sizing.engine import PortfolioContext, PositionSizingEngine, SizingRejected
from services.quant.scanner import QuantScanner, ScanResult
from services.risk.gap_risk import gap_risk_score
from services.risk.master_controller import ThrottleLevel, throttle_factor, throttle_level

MAX_NEW_PER_SESSION = 5          # TradingPipeline.max_new_positions


class HistoryProvider:
    """Serves preloaded daily bars, never the simulated day or later."""

    def __init__(self, bars: dict[str, list[Bar]]) -> None:
        self.bars = {s: sorted(v, key=lambda b: b.ts) for s, v in bars.items()}
        self._days = {s: [b.ts.date() for b in v] for s, v in self.bars.items()}

    def get_bars(self, symbol: str, end: datetime, days: int) -> list[Bar]:
        i = bisect_left(self._days.get(symbol, []), end.date())
        if i == 0:
            raise MarketDataUnavailable(f"{symbol}: no history before {end.date()}")
        return self.bars[symbol][max(0, i - days):i]

    def get_quote(self, symbol: str, at: datetime) -> Quote:
        raise MarketDataUnavailable("history has no quotes")

    def on(self, symbol: str, day: date) -> Optional[Bar]:
        days = self._days.get(symbol, [])
        i = bisect_left(days, day)
        return self.bars[symbol][i] if i < len(days) and days[i] == day else None


@dataclass(frozen=True)
class Outcome:
    total_return: float
    annual_return: float
    max_drawdown: float
    trades: int                  # closed positions
    win_rate: float
    average_invested: float      # share of equity in stocks, averaged over the days
    by_year: dict[int, float]


@dataclass
class _Held:
    qty: float
    cost: float                  # what was paid, costs included
    plan: object
    opened: int                  # index of the session it was bought


def _outcome(curve: list[tuple[date, float]], start: float, wins: int, trades: int,
             invested: list[float]) -> Outcome:
    peak, worst = start, 0.0
    year_end: dict[int, float] = {}
    for day, equity in curve:
        peak = max(peak, equity)
        worst = max(worst, 1 - equity / peak)
        year_end[day.year] = equity
    by_year, previous = {}, start
    for year in sorted(year_end):
        by_year[year] = year_end[year] / previous - 1
        previous = year_end[year]
    final = curve[-1][1]
    years = max((curve[-1][0] - curve[0][0]).days / 365.25, 1 / 365.25)
    return Outcome(total_return=final / start - 1, annual_return=(final / start) ** (1 / years) - 1,
                   max_drawdown=worst, trades=trades, win_rate=wins / trades if trades else 0.0,
                   average_invested=sum(invested) / len(invested) if invested else 0.0, by_year=by_year)


def buy_and_hold(provider: HistoryProvider, symbols: list[str], days: list[date], cash: float) -> Outcome:
    """Equal money in each symbol that has a price on the first day, then never touched."""
    first = {s: provider.on(s, days[0]) for s in symbols}
    units = {s: (cash / sum(1 for b in first.values() if b)) / b.open for s, b in first.items() if b}
    last = {s: first[s].open for s in units}
    curve = []
    for day in days:
        for s in units:
            bar = provider.on(s, day)
            if bar:
                last[s] = bar.close
        curve.append((day, sum(units[s] * last[s] for s in units)))
    return _outcome(curve, cash, 0, 0, [1.0] * len(days))


class RuleSimulator:
    def __init__(self, provider: HistoryProvider, symbols: list[str], themes: dict[str, list[str]],
                 config: RiskConfig | None = None) -> None:
        self.provider, self.symbols, self.themes = provider, symbols, themes
        self.config = config or RiskConfig()
        self.scanner = QuantScanner(MarketDataService(provider), min_dollar_volume=1_000_000)
        self._scans: dict[date, list[ScanResult]] = {}       # the same for every holding period

    def _scan(self, day: date) -> list[ScanResult]:
        if day not in self._scans:
            as_of = datetime.combine(day, time(14, 45), tzinfo=timezone.utc)
            self._scans[day] = self.scanner.scan(self.symbols, as_of)
        return self._scans[day]

    def run(self, days: list[date], horizon: str, cash: float, cost_bps: float) -> Outcome:
        if horizon not in HORIZON_TRADING_DAYS:
            raise ValueError(f"unknown holding period {horizon!r}")
        cost = cost_bps / 10_000
        model, skeptic = MockDecisionModel(), MockSkepticModel()
        calibration, loss = CalibrationTracker(), LossControlEngine()
        sizing = PositionSizingEngine(config=self.config, whole_shares_only=True)
        allocation = CapitalAllocationEngine(config=self.config)
        held: dict[str, _Held] = {}
        mark: dict[str, float] = {}
        settled, unsettled = cash, 0.0
        peak, wins, trades = cash, 0, 0
        curve: list[tuple[date, float]] = []
        invested: list[float] = []

        def sell(symbol: str, price: float) -> None:
            nonlocal unsettled, wins, trades
            position = held.pop(symbol)
            proceeds = position.qty * price * (1 - cost)
            unsettled += proceeds
            trades += 1
            wins += proceeds > position.cost
            sizing.record_trade_result(proceeds - position.cost, position.qty * position.plan.stop_distance)

        for n, day in enumerate(days):
            settled, unsettled = settled + unsettled, 0.0                    # T+1
            as_of = datetime.combine(day, time(14, 45), tzinfo=timezone.utc)
            sold_today: set[str] = set()

            for symbol in list(held):
                bar = self.provider.on(symbol, day)
                if bar is None:
                    continue
                plan = held[symbol].plan
                if bar.open <= plan.stop_price:                              # gapped through the stop
                    sell(symbol, bar.open)
                elif exit_reason(plan, bar.open, n - held[symbol].opened):
                    sell(symbol, bar.open)
                elif bar.low <= plan.stop_price:
                    sell(symbol, plan.stop_price)
                else:
                    continue
                sold_today.add(symbol)

            equity = settled + unsettled + sum(p.qty * mark[s] for s, p in held.items())
            level = throttle_level(max(0.0, 1 - equity / peak), self.config)
            entries = level in (ThrottleLevel.NORMAL, ThrottleLevel.REDUCED_SIZE)
            candidates = []
            for scan in (self._scan(day)[: MAX_NEW_PER_SESSION * 3] if entries else []):
                symbol, bar = scan.symbol, self.provider.on(scan.symbol, day)
                if bar is None or symbol in held or symbol in sold_today:
                    continue
                ctx = DecisionContext(scan=scan, as_of=as_of)
                decision = validate_decision(model.decide(ctx))
                decision = decision.model_copy(update={"expected_horizon": horizon})
                if decision.action.value != "BUY":
                    continue
                critique = skeptic.critique(decision, ctx)
                if critique.recommends_veto:
                    continue
                proposal = TradeProposal(symbol=symbol, side=Action.BUY, source=ProposalSource.AI,
                                         decision=decision, skeptic=critique, created_at=as_of)
                ask = bar.open * (1 + cost)
                try:
                    stop = loss.plan(proposal, list(scan.bars), ask, gap_risk_score(list(scan.bars)))
                    notional = {s: p.qty * mark[s] for s, p in held.items()}
                    theme_exposure: dict[str, float] = {}
                    for s, value in notional.items():
                        for theme in self.themes.get(s, []):
                            theme_exposure[theme] = theme_exposure.get(theme, 0.0) + value
                    candidates.append(sizing.size(
                        proposal, stop, Quote(symbol=symbol, ts=as_of,
                              bid=bar.open, ask=bar.open, bid_size=0, ask_size=0,
                              source="history"),
                        PortfolioContext(
                            equity=equity, settled_cash=settled, existing_exposure=notional,
                            theme_exposure=theme_exposure, symbol_themes=self.themes,
                            correlation_to_book=self._correlation(scan, held, as_of),
                            adv_shares=sum(b.volume for b in scan.bars[-20:]) / 20,
                            throttle_factor=throttle_factor(level, self.config)),
                        calibration.calibrate(decision.confidence)))
                except (NoStopPlanError, SizingRejected):
                    continue

            accepted = allocation.allocate(
                candidates, equity=equity, settled_cash=settled,
                current_exposure_notional=sum(p.qty * mark[s] for s, p in held.items())).accepted
            for sized in accepted[:MAX_NEW_PER_SESSION]:
                symbol, plan = sized.proposal.symbol, sized.stop_plan
                paid = sized.qty * plan.entry_price
                if paid > settled:
                    continue
                settled -= paid
                held[symbol] = _Held(qty=sized.qty, cost=paid, plan=plan, opened=n)
                mark[symbol] = plan.entry_price
                if self.provider.on(symbol, day).low <= plan.stop_price:     # stopped out the day it was bought
                    sell(symbol, plan.stop_price)

            for symbol in held:
                bar = self.provider.on(symbol, day)
                if bar:
                    mark[symbol] = bar.close
            stocks = sum(p.qty * mark[s] for s, p in held.items())
            equity = settled + unsettled + stocks
            peak = max(peak, equity)
            curve.append((day, equity))
            invested.append(stocks / equity)
        return _outcome(curve, cash, wins, trades, invested)

    def _correlation(self, scan: ScanResult, held: dict, as_of: datetime) -> float:
        def returns(closes: list[float]) -> list[float]:
            return [b / a - 1 for a, b in zip(closes, closes[1:])]

        series = {}
        for symbol in held:
            try:
                series[symbol] = returns([b.close for b in self.provider.get_bars(symbol, as_of, 40)])
            except MarketDataUnavailable:
                series[symbol] = []
        return max_abs_correlation_to_book(returns([b.close for b in scan.bars]), series)

from datetime import datetime, timedelta, timezone

from packages.schemas.core import Bar
from services.quant.strategy_compare import HistoryProvider, RuleSimulator, buy_and_hold


def bars(symbol, closes, low_factor=0.995):
    day, out, previous = datetime(2024, 1, 1, 20, tzinfo=timezone.utc), [], closes[0]
    for c in closes:
        while day.weekday() >= 5:
            day += timedelta(days=1)
        out.append(Bar(symbol=symbol, ts=day, open=previous, high=max(previous, c) * 1.005,
                       low=min(previous, c) * low_factor, close=c, volume=5_000_000, source="test"))
        previous = c
        day += timedelta(days=1)
    return out


def rising(n, step=0.004):
    return [20 * (1 + step) ** i for i in range(n)]


def test_history_never_shows_the_simulated_day_or_later():
    history = bars("AAA", rising(30))
    provider = HistoryProvider({"AAA": history})
    seen = provider.get_bars("AAA", history[10].ts, 40)
    assert seen[-1].ts.date() == history[9].ts.date() and len(seen) == 10


def test_a_longer_holding_period_trades_less_often_and_both_make_money_in_a_steady_rise():
    history = bars("AAA", rising(160))
    provider = HistoryProvider({"AAA": history})
    days = [b.ts.date() for b in history][40:]
    simulator = RuleSimulator(provider, ["AAA"], {})
    week = simulator.run(days, "1w", 10_000, cost_bps=5)
    month = simulator.run(days, "1m", 10_000, cost_bps=5)
    assert week.trades > month.trades > 0
    assert week.total_return > 0 and month.total_return > 0
    assert simulator.run(days, "1w", 10_000, cost_bps=50).total_return < week.total_return


def test_a_crash_is_cut_by_the_stop_while_holding_loses_all_of_it():
    closes = rising(70) + [rising(70)[-1] * 0.5] * 10
    history = bars("AAA", closes)
    provider = HistoryProvider({"AAA": history})
    days = [b.ts.date() for b in history][40:]
    rule = RuleSimulator(provider, ["AAA"], {}).run(days, "1w", 10_000, cost_bps=5)
    held = buy_and_hold(provider, ["AAA"], days, 10_000)
    assert held.max_drawdown > 0.45
    assert rule.max_drawdown < held.max_drawdown / 2       # position and theme caps keep most of it in cash

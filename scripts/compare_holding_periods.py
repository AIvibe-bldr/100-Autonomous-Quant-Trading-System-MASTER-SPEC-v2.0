"""Compare the current buying rule, held 5 / 21 / 63 trading days, with simply holding the market.

  python3 scripts/compare_holding_periods.py [--years 5]

Read-only: downloads Alpaca daily bars (APCA_* keys) and prints a table.  Places no order, changes no setting,
writes no file."""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, time, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common.calendar import ET
from services.composition import DEFAULT_SYMBOLS, DEFAULT_THEMES
from services.market_data.alpaca_provider import AlpacaMarketDataProvider
from services.market_data.service import MarketDataUnavailable
from services.quant.strategy_compare import HistoryProvider, Outcome, RuleSimulator, buy_and_hold

MARKET = "SPY"
PERIODS = (("1w", "5日で売る（今の設定）"), ("1m", "21日で売る（約1か月）"), ("3m", "63日で売る（約3か月）"))
WARMUP = 60                       # sessions of history the rule needs before the first simulated day
COSTS_BPS = ((5.5, "費用ふつう"), (20.0, "費用きびしめ"))


def _row(label: str, o: Outcome, trades: bool = True) -> str:
    detail = f"  取引 {o.trades:5d}回  勝率 {o.win_rate:4.0%}" if trades else ""
    return (f"  {label}\n    合計 {o.total_return:+7.1%}  年あたり {o.annual_return:+6.1%}  "
            f"最大の落ち込み {o.max_drawdown:5.1%}  株に入れていた割合 {o.average_invested:4.0%}{detail}\n    年ごと: "
            + "  ".join(f"{y} {r:+.0%}" for y, r in sorted(o.by_year.items())))


def report(provider: HistoryProvider, symbols: list[str], cash_levels=(670.32, 100_000.0)) -> None:
    days = [b.ts.date() for b in provider.bars[MARKET]][WARMUP:]
    print(f"期間: {days[0]} 〜 {days[-1]}（{len(days)}営業日）/ 対象 {len(symbols)}銘柄\n")
    print("=== 何もせず持ち続けた場合（これに勝てるかが基準） ===")
    print(_row("市場全体（SPY）", buy_and_hold(provider, [MARKET], days, 670.32), trades=False))
    print(_row("対象の銘柄を同じ額ずつ（※今の目で選んだ銘柄なので高めに出る）",
               buy_and_hold(provider, symbols, days, 670.32), trades=False))
    simulator = RuleSimulator(provider, symbols, DEFAULT_THEMES)
    for cash in cash_levels:
        for bps, cost_label in COSTS_BPS:
            print(f"\n=== 今の買いルール / 資金 ${cash:,.0f} / {cost_label}（片道 {bps / 100:.3f}%） ===")
            for horizon, label in PERIODS:
                print(_row(label, simulator.run(days, horizon, cash, bps)), flush=True)
    print("\n注意: 過去の結果は、この先の利益を約束しません。ニュース・決算日・実際の気配値は再現していません。")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--years", type=int, default=5)
    args = parser.parse_args(argv)
    try:
        source = AlpacaMarketDataProvider.from_env()
        # New York's date: at night in New York the UTC date is already tomorrow, and the free plan then refuses
        # the consolidated bars for what it sees as today
        now = datetime.combine(datetime.now(ET).date(), time(12), tzinfo=timezone.utc)
        sessions = args.years * 252 + WARMUP
        bars = {MARKET: source.get_bars(MARKET, now, sessions)}
    except MarketDataUnavailable as e:
        print(f"株価を取得できません: {e}（APCA_API_KEY_ID / APCA_API_SECRET_KEY が必要です）", file=sys.stderr)
        return 2
    symbols = []
    for symbol in DEFAULT_SYMBOLS:
        try:
            bars[symbol] = source.get_bars(symbol, now, sessions)
            symbols.append(symbol)
        except MarketDataUnavailable as e:
            print(f"{symbol}: 取得できないので除きます（{e}）", file=sys.stderr)
    if source.bars_feed_notice:
        print(f"注意: {source.bars_feed_notice}", file=sys.stderr)
    print(f"株価を取得しました（{len(symbols)}銘柄）。計算中…", flush=True)
    report(HistoryProvider(bars), symbols)
    return 0


if __name__ == "__main__":
    sys.exit(main())

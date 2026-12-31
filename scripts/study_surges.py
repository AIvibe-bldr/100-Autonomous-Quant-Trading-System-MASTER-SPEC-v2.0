"""What was visible before big rises — and how often the same signs led nowhere.

  python3 scripts/study_surges.py [--years 5] [--limit 300]

Read-only: downloads Alpaca daily bars for US stocks (listed and delisted) and prints a table.  Places no
order, changes no setting, writes no file.  --limit studies only every n-th stock, for a quick trial."""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.alpha_factory.surge_study import MIN_DOLLAR_VOLUME, SurgeStudy, report
from services.market_data.alpaca_history import AlpacaHistory
from services.market_data.service import MarketDataUnavailable

BATCH = 100
IEX_SHARE = 0.03                 # IEX carries roughly this part of the market's volume


def run(source: AlpacaHistory, today: date, years: int = 5, limit: int = 0) -> str:
    end = today - timedelta(days=1)          # the free plan refuses today's consolidated bars
    end, notice = source.choose_feed(end)
    if notice:
        print(notice, flush=True)
    start = end - timedelta(days=years * 365 + 400)          # one extra year to judge "a year's high"
    active = source.symbols("active")
    try:
        gone = sorted(set(source.symbols("inactive")) - set(active))
    except MarketDataUnavailable as e:
        print(f"上場廃止の一覧は取れませんでした（{e}）", file=sys.stderr)
        gone = []
    symbols = active + gone
    if limit and limit < len(symbols):
        symbols = symbols[::len(symbols) // limit][:limit]
    print(f"対象の候補 {len(symbols)}銘柄（上場中 {len(active)} / 上場廃止 {len(gone)}）", flush=True)
    study = SurgeStudy(split=end - timedelta(days=int(years * 365 * 0.3)), last_day=end,
                       min_dollar_volume=MIN_DOLLAR_VOLUME * (IEX_SHARE if source.feed == "iex" else 1))
    for n in range(0, len(symbols), BATCH):
        for rows in source.daily_bars(symbols[n:n + BATCH], start, end).values():
            study.add_symbol(rows)
        print(f"\r  {min(n + BATCH, len(symbols))}/{len(symbols)}", end="", file=sys.stderr, flush=True)
    print(file=sys.stderr)
    return (f"{notice}\n" if notice else "") + report(study)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--years", type=int, default=5)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args(argv)
    try:
        print(run(AlpacaHistory(), datetime.now(timezone.utc).date(), args.years, args.limit))
    except MarketDataUnavailable as e:
        print(f"株価を取得できません: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

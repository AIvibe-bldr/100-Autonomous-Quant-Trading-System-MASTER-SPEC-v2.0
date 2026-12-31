"""Daily AI shadow test: the AI reads stocks with a surge sign and its BUY / SKIP is only recorded.

  python3 scripts/shadow_judge.py --dir /var/lib/quant/shadow            # judge today's candidates
  python3 scripts/shadow_judge.py --dir /var/lib/quant/shadow --report   # how did the verdicts turn out?

Places no order and changes no setting.  Needs APCA_* (prices, news) and MY_ANTHROPIC_API_KEY.  Spending stops
at QUANT_SHADOW_MONTHLY_USD (default 20) per calendar month.  Run before the US market opens."""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from packages.common.calendar import ET
from packages.common.llm_client import LLMUnavailableError, get_client
from packages.common.llm_usage import LLMUsageLedger, MeteredClient, prices_from_env
from services.alpha_factory.shadow_judge import (
    NEWS_DAYS, REPEAT_AFTER_DAYS, JudgeError, build_prompt, entry_day, evaluate, find_candidates, judge, pick,
)
from services.alpha_factory.surge_study import MIN_DOLLAR_VOLUME
from services.market_data.alpaca_history import IEX_SHARE, AlpacaHistory
from services.market_data.service import MarketDataUnavailable
from services.news.alpaca_news import AlpacaNewsSource
from services.news.source import NewsUnavailable

BATCH = 100
MODEL = "claude-opus-5-6"
PRICES = {MODEL: (4.0, 20.0)}          # USD per 1M tokens (input, output)


def load(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def bars_for(source: AlpacaHistory, symbols: list[str], start: date, end: date) -> dict:
    out: dict = {}
    for n in range(0, len(symbols), BATCH):
        out.update(source.daily_bars(symbols[n:n + BATCH], start, end))
    return out


def run(records_path: Path, source: AlpacaHistory, news_source, client, model: str, ledger: LLMUsageLedger,
        now: datetime, monthly_usd: float) -> int:
    records = load(records_path)
    month = now.strftime("%Y-%m")
    spent = sum(r.get("cost_usd") or 0 for r in records if r["judged_at"].startswith(month))
    if spent >= monthly_usd:
        print(f"今月のAI費用が上限 ${monthly_usd:.2f} に達しています（${spent:.2f}）。何もしません。")
        return 0
    end, notice = source.choose_feed(now.astimezone(ET).date() - timedelta(days=1))
    if notice:
        print(notice)
    spy = source.daily_bars(["SPY"], end - timedelta(days=10), end).get("SPY")
    if not spy:
        print("市場の最新の日が分からないので、中止します。", file=sys.stderr)
        return 1
    last_day = spy[-1][0]
    if any(r["data_day"] == last_day.isoformat() for r in records):
        print(f"{last_day} の分は記録済みです。")
        return 0
    bars = bars_for(source, source.symbols("active"), last_day - timedelta(days=400), last_day)
    threshold = MIN_DOLLAR_VOLUME * (IEX_SHARE if source.feed == "iex" else 1)
    found = find_candidates(bars, last_day, threshold)
    recent = {r["symbol"] for r in records
              if (last_day - date.fromisoformat(r["data_day"])).days < REPEAT_AFTER_DAYS}
    chosen = pick(found, last_day, recent)
    print(f"{last_day}: 兆しのある銘柄 {len(found)}、AIが読むのは {len(chosen)}銘柄")
    done = failed = 0
    records_path.parent.mkdir(parents=True, exist_ok=True)
    for symbol, signs, rows in chosen:
        if spent >= monthly_usd:
            break
        before = ledger.total_cost_usd() or 0.0
        try:
            news = news_source.fetch([symbol], now - timedelta(days=NEWS_DAYS), now)
            verdict = judge(client, model, build_prompt(symbol, signs, rows, news))
        except (NewsUnavailable, JudgeError, RuntimeError) as e:       # incl. the run's budget cap
            failed += 1
            print(f"  {symbol}: 判断できず（{e}）", file=sys.stderr)
            continue
        cost = (ledger.total_cost_usd() or 0.0) - before
        spent += cost
        record = {"judged_at": now.isoformat(), "data_day": last_day.isoformat(),
                  "entry_day": entry_day(now).isoformat(), "symbol": symbol, "signs": signs,
                  "news": len(news), "model": model, "feed": source.feed, "cost_usd": round(cost, 6),
                  **verdict.model_dump()}
        with records_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        done += 1
        print(f"  {symbol:6} {verdict.verdict:4} {verdict.reason}")
    print(f"記録 {done}件 / 失敗 {failed}件 / 今月のAI費用の合計 ${spent:.3f}")
    return 1 if chosen and not done else 0


def report(records_path: Path, source: AlpacaHistory, now: datetime) -> int:
    records = load(records_path)
    if not records:
        print("まだ記録がありません。")
        return 0
    end, notice = source.choose_feed(now.astimezone(ET).date() - timedelta(days=1))
    if notice:
        print(notice)
    first = min(date.fromisoformat(r["data_day"]) for r in records)
    bars = bars_for(source, sorted({r["symbol"] for r in records}), first - timedelta(days=10), end)
    print(evaluate(records, bars, end))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dir", required=True, help="where the verdicts are kept")
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args(argv)
    records_path = Path(args.dir) / "judgments.jsonl"
    now = datetime.now(timezone.utc)
    try:
        if args.report:
            return report(records_path, AlpacaHistory(), now)
        model = os.environ.get("QUANT_SHADOW_MODEL", MODEL)
        ledger = LLMUsageLedger(prices={**PRICES, **prices_from_env()})
        client = MeteredClient(get_client(), ledger, "shadow-judge", model)
        return run(records_path, AlpacaHistory(), AlpacaNewsSource.from_env(), client, model, ledger, now,
                   float(os.environ.get("QUANT_SHADOW_MONTHLY_USD", "20")))
    except (MarketDataUnavailable, NewsUnavailable, LLMUnavailableError) as e:
        print(f"実行できません: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

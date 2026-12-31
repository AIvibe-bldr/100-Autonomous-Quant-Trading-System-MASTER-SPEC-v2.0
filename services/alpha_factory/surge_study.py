"""Surge study (research only — never places an order).

For many stocks and many past days: which signs were visible at the close, and what happened next if the stock
was bought at the following open.  Counting the failures matters as much as counting the surges.

The signs and thresholds below were fixed BEFORE looking at any result.  Results are split into an earlier and
a later period: a sign that only works in one of them is luck until shown otherwise.  A sign that works in both
is a candidate for further testing, not a trading rule."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Optional

HOLD = 21                     # trading days looked ahead (about one month)
SURGE = 0.30                  # a surge: the price reached +30% within HOLD days
CRASH = 0.20                  # a crash: the price reached -20% within HOLD days
STOP = 0.10                   # the trade cuts its loss at -10%
COST = 0.002                  # each way; small stocks have wide spreads
STEP = 5                      # look at each stock every STEP days, so observations overlap less
MIN_DOLLAR_VOLUME = 2_000_000.0      # judged on the 60 days BEFORE the observation day

SIGNS = (
    ("all", "すべて（基準）"),
    ("volume", "出来高が急増（普段の3倍以上の日に上昇）"),
    ("high", "1年の高値を更新"),
    ("momentum", "20日で+20%以上"),
    ("gap", "窓を開けて急騰（+8%以上で始まり、そのまま強い）"),
    ("rebound", "半値以下の安値圏から5日で+15%"),
    ("breakout", "静かな値動きから出来高を伴って上放れ"),
    ("volume+high", "出来高急増かつ1年の高値"),
)


@dataclass
class Tally:
    count: int = 0
    surges: int = 0
    crashes: int = 0
    wins: int = 0
    total_return: float = 0.0

    def add(self, surged: bool, crashed: bool, result: float) -> None:
        self.count += 1
        self.surges += surged
        self.crashes += crashed
        self.wins += result > 0
        self.total_return += result


@dataclass
class SurgeStudy:
    split: date               # observations from this day on belong to the later period
    last_day: date            # the newest day in the data: a shorter series before it means the stock stopped
    tallies: dict[tuple[str, str], Tally] = field(default_factory=dict)
    symbols: int = 0
    min_dollar_volume: float = MIN_DOLLAR_VOLUME

    def tally(self, sign: str, period: str) -> Tally:
        return self.tallies.setdefault((sign, period), Tally())

    def add_symbol(self, rows: list[tuple[date, float, float, float, float, float]]) -> None:
        """`rows`: (day, open, high, low, close, volume), oldest first."""
        if len(rows) < 80:
            return
        self.symbols += 1
        still_trading = (self.last_day - rows[-1][0]).days <= 7
        for i in range(60, len(rows) - 1, STEP):
            signs = signs_at(rows, i, self.min_dollar_volume)
            if signs is None:
                continue
            outcome = outcome_after(rows, i, still_trading)
            if outcome is None:
                continue
            period = "late" if rows[i][0] >= self.split else "early"
            for sign in signs:
                self.tally(sign, period).add(*outcome)


def signs_at(rows: list, i: int, min_dollar_volume: float = MIN_DOLLAR_VOLUME) -> Optional[list[str]]:
    """Signs visible at the close of day `i`, using nothing later.  None: too thin to trade."""
    before = rows[i - 60:i]
    volume_before = sum(r[5] for r in before) / 60
    if sum(r[4] * r[5] for r in before) / 60 < min_dollar_volume or volume_before <= 0:
        return None
    _, open_, _, _, close, volume = rows[i]
    previous = rows[i - 1][4]
    if close <= 0 or previous <= 0 or rows[i - 20][4] <= 0 or rows[i - 5][4] <= 0:
        return None
    found = ["all"]
    surge_volume = volume >= 3 * volume_before and close > previous
    year = rows[i - 252:i] if i >= 252 else None
    new_high = year is not None and close > max(r[4] for r in year)
    if surge_volume:
        found.append("volume")
    if new_high:
        found.append("high")
    if close / rows[i - 20][4] - 1 >= 0.20:
        found.append("momentum")
    if open_ / previous - 1 >= 0.08 and close >= open_:
        found.append("gap")
    if year is not None and close <= 0.5 * max(r[4] for r in year) and close / rows[i - 5][4] - 1 >= 0.15:
        found.append("rebound")
    recent = [r[4] for r in rows[i - 20:i]]
    quiet = (max(recent) - min(recent)) / min(recent) <= 0.10 if min(recent) > 0 else False
    if quiet and close > max(recent) and volume >= 2 * volume_before:
        found.append("breakout")
    if surge_volume and new_high:
        found.append("volume+high")
    return found


def outcome_after(rows: list, i: int, still_trading: bool) -> Optional[tuple[bool, bool, float]]:
    """(surged, crashed, return of the trade) for a buy at the next open.  The trade keeps a -10% stop and is
    closed after HOLD days.  A surge counts only while the trade is still held.  None: the future is not known
    yet (the data ends before HOLD days and the stock still trades)."""
    future = rows[i + 1:i + 1 + HOLD]
    if len(future) < HOLD and still_trading:
        return None
    entry = future[0][1]
    if entry <= 0:
        return None
    stop = entry * (1 - STOP)
    surged = crashed = False
    exit_price = None
    for _, open_, high, low, _, _ in future:
        crashed = crashed or low <= entry * (1 - CRASH)          # what the stock did, stop or no stop
        if exit_price is None:
            if low <= stop:
                exit_price = min(open_, stop)
            elif high >= entry * (1 + SURGE):
                surged = True
    if exit_price is None:
        exit_price = future[-1][4]          # a delisted stock ends at its last price, which flatters it
    result = exit_price * (1 - COST) / (entry * (1 + COST)) - 1
    return surged, crashed, result


def report(study: SurgeStudy) -> str:
    lines = [f"調べた銘柄 {study.symbols}。{HOLD}営業日先まで。急騰=+{SURGE:.0%}に到達、暴落=-{CRASH:.0%}に到達。",
             f"平均損益は「翌朝に買い、-{STOP:.0%}で損切り、{HOLD}日で売る」場合の1回あたり（費用込み）。"]
    for period, title in (("early", f"前半（{study.split} より前）"), ("late", f"後半（{study.split} 以降）")):
        base = study.tally("all", period)
        lines.append(f"\n=== {title} ===")
        for key, label in SIGNS:
            t = study.tally(key, period)
            if t.count < 30:
                lines.append(f"■{label}\n  回数 {t.count}（少なすぎて判断できません）")
                continue
            lift = (t.surges / t.count) / (base.surges / base.count) if base.surges else 0.0
            lines.append(f"■{label}\n  回数 {t.count}  急騰 {t.surges / t.count:.1%}（基準の{lift:.1f}倍）"
                         f"  暴落 {t.crashes / t.count:.1%}\n  勝率 {t.wins / t.count:.0%}"
                         f"  平均損益 {t.total_return / t.count:+.2%}")
    lines.append("\n注意: 上場廃止株は取れた分だけです。過去の傾向は、この先を約束しません。")
    return "\n".join(lines)

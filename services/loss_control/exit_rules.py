"""When a held position is due to be sold, besides by its protective stop (§33): the profit target or the end of the
planned holding period.  Pure — the pipeline reads the quote and the books, and does the selling."""
from __future__ import annotations

from typing import Optional

from packages.schemas.core import StopPlan

HORIZON_TRADING_DAYS = {"1d": 1, "1w": 5, "1m": 21, "3m": 63, "6m": 126}


def exit_reason(plan: StopPlan, bid: Optional[float], sessions_held: int) -> Optional[str]:
    """"target", "time" or None.  `bid` is what a sale would get now (None: unknown, so the target is not judged);
    `sessions_held` counts trading days since the day the position was opened."""
    if bid is not None and bid >= plan.profit_target:
        return "target"
    days = HORIZON_TRADING_DAYS.get(plan.holding_horizon)      # an unknown horizon never sells on a guessed date
    if days is not None and sessions_held >= days:
        return "time"
    return None

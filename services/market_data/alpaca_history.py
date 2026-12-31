"""Bulk daily history for research: every US stock Alpaca knows, many symbols per request.  GET only.

The list of stocks comes from Alpaca's asset endpoint (reference data on the paper host) and includes ones
that stopped trading, so a study does not look only at today's survivors.  Bars are split/dividend adjusted
and come from the consolidated (SIP) feed, like `alpaca_provider`; `choose_feed` falls back, and says so,
when the plan refuses it."""
from __future__ import annotations

import os
import re
import time
import urllib.parse
from datetime import date, timedelta
from typing import Any, Callable

from services.market_data.alpaca_provider import DATA_BASE_URL, _urllib_get
from services.market_data.service import MarketDataUnavailable

ASSETS_URL = "https://paper-api.alpaca.markets/v2/assets"
IEX_SHARE = 0.03                 # IEX carries roughly this part of the market's volume
EXCHANGES = {"NYSE", "NASDAQ", "AMEX", "ARCA", "BATS"}
# funds (some are leveraged), and securities that are not ordinary shares
_NOT_A_SHARE = re.compile(r"\b(ETF|ETN|FUND|WARRANTS?|UNITS?|RIGHTS?|PREFERRED|2X|3X)\b|PROSHARES|DIREXION",
                          re.IGNORECASE)
_KEY_PAIRS = (("APCA_API_KEY_ID", "APCA_API_SECRET_KEY"),
              ("QUANT_ALPACA_TRADING_KEY_ID", "QUANT_ALPACA_TRADING_SECRET"))
Bars = dict[str, list[tuple[date, float, float, float, float, float]]]     # day, open, high, low, close, volume


class AlpacaHistory:
    def __init__(self, http_get: Callable[[str, dict[str, str]], Any] = _urllib_get,
                 pause: float = 0.4, sleep: Callable[[float], None] = time.sleep) -> None:
        self._get, self._pause, self._sleep = http_get, pause, sleep
        self.feed = "sip"

    def choose_feed(self, end: date) -> tuple[date, str]:
        """Ask for a few days of one liquid symbol to learn what this plan allows.  Returns the last day to ask
        for and a notice to show (empty when the consolidated bars are available up to `end`)."""
        refused = None
        for feed, last in (("sip", end), ("sip", end - timedelta(days=7)), ("iex", end)):
            self.feed = feed
            try:
                self._bars_page(["SPY"], last - timedelta(days=10), last, None)
            except MarketDataUnavailable as e:
                if "HTTP 403" not in str(e):
                    raise
                refused = e
                continue
            if feed == "iex":
                return last, "取引所全体の株価は断られたので、IEXだけの株価を使います（出来高は市場の数%分です）。"
            return last, "" if last == end else f"直近の株価は断られたので、{last} までを使います。"
        raise refused

    def _bars_page(self, symbols: list[str], start: date, end: date, token: str | None) -> Any:
        params = {"symbols": ",".join(symbols), "timeframe": "1Day", "start": start.isoformat(),
                  "end": end.isoformat(), "adjustment": "all", "feed": self.feed, "limit": 10000}
        if token:
            params["page_token"] = token
        return self._request(f"{DATA_BASE_URL}/v2/stocks/bars?{urllib.parse.urlencode(params)}")

    def _request(self, url: str, key_pair: tuple[str, str] = _KEY_PAIRS[0]) -> Any:
        key, secret = (os.environ.get(name, "") for name in key_pair)
        if not key or not secret:
            raise MarketDataUnavailable(f"{key_pair[0]} / {key_pair[1]} are not set")
        for attempt in range(5):
            self._sleep(self._pause)                    # stay under the free plan's 200 requests a minute
            try:
                return self._get(url, {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret})
            except MarketDataUnavailable as e:
                if "HTTP 429" not in str(e) or attempt == 4:
                    raise
                self._sleep(20)

    def symbols(self, status: str) -> list[str]:
        """`status` is "active" or "inactive".  Either of the two key pairs may own the asset endpoint."""
        url = f"{ASSETS_URL}?{urllib.parse.urlencode({'status': status, 'asset_class': 'us_equity'})}"
        failure = None
        for pair in _KEY_PAIRS:
            try:
                assets = self._request(url, pair)
                break
            except MarketDataUnavailable as e:
                failure = e
        else:
            raise failure
        return sorted({a["symbol"] for a in assets
                       if a.get("exchange") in EXCHANGES and re.fullmatch(r"[A-Z]{1,5}", a.get("symbol", ""))
                       and not _NOT_A_SHARE.search(a.get("name") or "")})

    def daily_bars(self, symbols: list[str], start: date, end: date) -> Bars:
        """Symbols with no data are simply absent.  A symbol the API refuses is isolated and left out."""
        out: Bars = {}
        token = None
        while True:
            try:
                page = self._bars_page(symbols, start, end, token)
            except MarketDataUnavailable as e:
                if not any(code in str(e) for code in ("HTTP 400", "HTTP 422")):
                    raise
                if len(symbols) == 1:
                    return {}
                half = len(symbols) // 2
                return {**self.daily_bars(symbols[:half], start, end),
                        **self.daily_bars(symbols[half:], start, end)}
            for symbol, rows in (page.get("bars") or {}).items():
                out.setdefault(symbol, []).extend(
                    (date.fromisoformat(r["t"][:10]), r["o"], r["h"], r["l"], r["c"], r["v"]) for r in rows)
            token = page.get("next_page_token")
            if not token:
                return out

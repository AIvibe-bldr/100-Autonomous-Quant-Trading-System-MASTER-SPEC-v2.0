from datetime import date, timedelta

from services.alpha_factory.surge_study import SurgeStudy, outcome_after, report, signs_at
from services.market_data.alpaca_history import AlpacaHistory
from services.market_data.service import MarketDataUnavailable


def series(closes, volume=1_000_000):
    rows, previous = [], closes[0]
    for n, c in enumerate(closes):
        rows.append((date(2022, 1, 1) + timedelta(days=n), previous, max(previous, c), min(previous, c), c, volume))
        previous = c
    return rows


def test_signs_use_only_the_past():
    rows = series([10.0] * 300)
    rows[280] = rows[280][:4] + (13.0, 9_000_000)
    seen = signs_at(rows, 280)
    assert {"volume", "high", "momentum", "breakout", "volume+high"} <= set(seen)
    assert signs_at(rows[:281], 280) == seen                 # nothing after day 280 is read
    assert signs_at(series([10.0] * 300, volume=10), 280) is None          # too thin to trade


def test_outcome_counts_the_surge_and_the_stop():
    up = series([10.0] * 61 + [10 + 0.3 * k for k in range(1, 25)])
    surged, crashed, result = outcome_after(up, 60, True)
    assert surged and not crashed and result > 0.30
    down = series([10.0] * 61 + [10.0, 7.0] + [20.0] * 25)
    surged, crashed, result = outcome_after(down, 60, True)
    assert crashed and not surged                            # stopped out before the recovery
    assert result < -0.09
    assert outcome_after(up[:70], 60, True) is None          # the future is not known yet
    assert outcome_after(up[:70], 60, False) is not None     # delisted: that was the end


def test_report_splits_periods_and_refuses_to_judge_few_cases():
    study = SurgeStudy(split=date(2022, 10, 1), last_day=date(2023, 3, 1))
    study.add_symbol(series([10.0] * 400))
    text = report(study)
    assert "前半" in text and "後半" in text and "少なすぎて" in text
    assert study.tally("all", "early").count > 30


def test_history_retries_the_rate_limit_and_isolates_a_refused_symbol(monkeypatch):
    monkeypatch.setenv("APCA_API_KEY_ID", "k")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "s")
    calls = []

    def get(url, headers):
        calls.append(url)
        if len(calls) == 1:
            raise MarketDataUnavailable("Alpaca HTTP 429")
        if "BAD" in url:
            raise MarketDataUnavailable("Alpaca HTTP 400")
        return {"bars": {"GOOD": [{"t": "2024-01-02T05:00:00Z", "o": 1, "h": 2, "l": 1, "c": 2, "v": 3}]}}

    bars = AlpacaHistory(get, sleep=lambda s: None).daily_bars(["GOOD", "BAD"], date(2024, 1, 1), date(2024, 2, 1))
    assert bars == {"GOOD": [(date(2024, 1, 2), 1, 2, 1, 2, 3)]}


def test_funds_and_non_ordinary_securities_are_left_out(monkeypatch):
    monkeypatch.setenv("APCA_API_KEY_ID", "k")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "s")
    assets = [{"symbol": "ABC", "name": "Abc Inc. Common Stock", "exchange": "NYSE"},
              {"symbol": "TQQQ", "name": "ProShares UltraPro QQQ", "exchange": "NASDAQ"},
              {"symbol": "ABCW", "name": "Abc Inc. Warrant", "exchange": "NASDAQ"},
              {"symbol": "OTCX", "name": "Otc Co", "exchange": "OTC"},
              {"symbol": "RT", "name": "Realty Trust", "exchange": "NYSE"}]
    assert AlpacaHistory(lambda u, h: assets, sleep=lambda s: None).symbols("active") == ["ABC", "RT"]


def test_a_refused_feed_falls_back_and_says_so(monkeypatch):
    monkeypatch.setenv("APCA_API_KEY_ID", "k")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "s")

    def get(url, headers):
        if "feed=sip" in url:
            raise MarketDataUnavailable("Alpaca HTTP 403")
        return {"bars": {}}

    source = AlpacaHistory(get, sleep=lambda s: None)
    end, notice = source.choose_feed(date(2024, 3, 1))
    assert source.feed == "iex" and end == date(2024, 3, 1) and "IEX" in notice

    open_source = AlpacaHistory(lambda u, h: {"bars": {}}, sleep=lambda s: None)
    assert open_source.choose_feed(date(2024, 3, 1)) == (date(2024, 3, 1), "")

"""The daily summary is built only from recorded sessions, says plainly when the record is short, never predicts,
and never shows a distance to a goal (risk does not depend on it)."""
import json
from datetime import date, datetime, timezone

from packages.common.durable_store import SessionRecord
from services.supervisor.daily_summary import MIN_SESSIONS, build_daily_summary, render_text

AT = datetime(2026, 12, 22, 21, 0, tzinfo=timezone.utc)


def _rec(day: str, equity: float, day_pnl: float, detail: dict | None = None, **kw) -> SessionRecord:
    base = dict(session_date=day, model_tag="t", recorded_at=AT, equity=equity, cash=equity, high_water_mark=equity,
                drawdown=0.0, day_pnl=day_pnl, realized_pnl_total=0.0, fees_total=0.0, scanned=10, candidates=3,
                decision_candidates=3, skeptic_vetoes=1, audit_passed=2, risk_passed=2, orders_filled=0,
                stops_triggered=0, open_positions=0, data_warnings=0, risk_state="NORMAL", llm_cost_usd=None,
                detail_json=json.dumps(detail or {}))
    base.update(kw)
    return SessionRecord(**base)


HOLDING = {"symbol": "F", "qty": 5.0, "avg_cost": 11.75, "price": 12.0, "value": 60.0, "pnl": 1.25,
           "pnl_pct": 0.0213, "weight": 0.09,
           "plan": {"thesis": "x", "stop_price": 11.7, "profit_target": 14.0}}


def test_nothing_recorded_gives_no_summary():
    assert build_daily_summary([]) is None


def test_return_numbers_are_measured_from_the_starting_equity():
    recs = [_rec("2026-12-22", 670.0, 0.0), _rec("2026-12-23", 676.7, 6.7)]
    s = build_daily_summary(recs)
    assert s["session_date"] == "2026-12-23"
    assert s["start_equity"] == 670.0
    assert round(s["total_pct"], 4) == 0.01          # +1.00%
    assert round(s["day_pct"], 4) == round(6.7 / 670.0, 4)
    assert s["sessions"] == 2


def test_a_short_record_is_called_short_and_the_goal_is_not_shown():
    s = build_daily_summary([_rec("2026-12-22", 670.0, 0.0)])
    text = render_text(s)
    assert f"1/{MIN_SESSIONS}" in text and "判断できません" in text
    assert "100倍" not in text and "目標" not in text


def test_holdings_show_pnl_and_the_distance_to_the_protective_stop():
    detail = {"holdings": [HOLDING], "fills": [{"symbol": "F", "side": "BUY", "qty": 5.0, "price": 11.75}]}
    s = build_daily_summary([_rec("2026-12-22", 670.0, 0.0, detail, orders_filled=1)])
    h = s["holdings"][0]
    assert h["symbol"] == "F" and round(h["stop_gap_pct"], 4) == round(12.0 / 11.7 - 1, 4)
    text = render_text(s)
    assert "F 5株 +2.13%" in text and "F 買い 5株" in text


def test_a_holding_close_to_its_stop_is_called_out_in_the_outlook():
    near = {**HOLDING, "price": 11.8}                   # 0.85% above the stop
    s = build_daily_summary([_rec("2026-12-22", 670.0, 0.0, {"holdings": [near]})])
    assert any("損切りラインまであと" in x for x in s["outlook"])


def test_a_non_normal_risk_state_asks_for_a_person():
    s = build_daily_summary([_rec("2026-12-22", 670.0, 0.0, risk_state="HALT_NEW_ENTRIES")])
    assert any("人の確認が必要" in x for x in s["outlook"])


def test_learnings_are_counts_and_reasons_not_opinions():
    detail = {"no_trade_reasons": ["AAPL: spread too wide", "MSFT: spread too wide", "NVDA: no valid quote"]}
    s = build_daily_summary([_rec("2026-12-22", 670.0, 0.0, detail, stops_triggered=1)])
    joined = "\n".join(s["learnings"])
    assert "損切りが 1 件" in joined and "spread too wide（2 件）" in joined and "疑う役が 1 件" in joined


def test_the_discord_text_fits_one_webhook_post_even_when_busy():
    detail = {"holdings": [{**HOLDING, "symbol": f"S{i}"} for i in range(12)],
              "fills": [{"symbol": f"S{i}", "side": "BUY", "qty": 1.0, "price": 1.0} for i in range(12)],
              "no_trade_reasons": [f"S{i}: reason {i}" for i in range(40)]}
    assert len(render_text(build_daily_summary([_rec("2026-12-22", 670.0, 0.0, detail)]))) < 1500


def test_the_next_trading_day_is_shown_when_known():
    s = build_daily_summary([_rec("2026-12-22", 670.0, 0.0)], next_session=date(2026, 12, 23))
    assert "2026-12-23" in render_text(s)


def test_the_largest_drop_is_the_worst_of_all_sessions_not_the_last_day():
    """Labelled 最大の落ち込み, but it carried only the last session's drawdown: a recovered account showed ~0%."""
    recs = [_rec("2026-12-21", 662.0, -8.0, drawdown=0.0111), _rec("2026-12-22", 672.0, 10.0, drawdown=0.0001)]
    s = build_daily_summary(recs)
    assert s["max_drawdown"] == 0.0111
    assert "最大の落ち込み 1.11%" in render_text(s)


def test_common_skip_reasons_are_grouped_and_said_in_japanese():
    """The IEX note contains a colon, so the summary showed only its tail: "the exchange's own book, not ..."."""
    iex = (" (IEX-only quote: the exchange's own book, not the market-wide spread — it can look wider than the "
           "real one)")
    detail = {"no_trade_reasons": [
        f"PANW: quote spread 4.03% exceeds cap 1.00% — no Decision call{iex}",
        f"PLTR: quote spread 6.23% exceeds cap 1.00% — no Decision call{iex}",
        "META: sizing rejected — META: not even one whole share fits the caps/cash (whole shares only)"]}
    lines = build_daily_summary([_rec("2026-12-24", 670.0, 0.0, detail)])["learnings"]
    assert "見送りの理由: 買値と売値の差が広すぎる（無料データの気配）（2 件）" in lines
    assert "見送りの理由: 1 株の値段が、使ってよい金額を超えている（1 件）" in lines
    assert not any("exchange's own book" in x for x in lines)


def test_no_holding_disappears_from_the_message_without_saying_so():
    """Six holdings, five listed: CCL was simply gone."""
    def text(n):
        detail = {"holdings": [{**HOLDING, "symbol": f"S{i}"} for i in range(n)]}
        return render_text(build_daily_summary([_rec("2026-12-22", 670.0, 0.0, detail)]))
    assert all(f"・S{i} " in text(6) for i in range(6)) and "ほか" not in text(6)
    assert "・ほか 2銘柄" in text(12)

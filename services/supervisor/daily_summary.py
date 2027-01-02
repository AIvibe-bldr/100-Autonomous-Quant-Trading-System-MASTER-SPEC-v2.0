"""The end-of-day summary a person reads on a phone: how the account did, what it holds, what the day showed,
and what comes next.

One source for two readers: the Discord message (`render_text`) and the ops dashboard page (the dict itself).
Pure: it takes the recorded sessions and returns plain data, so it cannot place, change or cancel anything.

Everything here is a FACT read from the recorded sessions. There is no prediction, no AI text, and no
"distance to the goal": risk never depends on how close the account is to any target, so the summary does
not show one either. A short record is said to be short (`min_sessions`), never presented as a result."""
from __future__ import annotations

import json
from collections import Counter
from datetime import date
from typing import Any, Optional, Sequence

from packages.common.durable_store import SessionRecord

MIN_SESSIONS = 60            # docs/paper_live_gate.md §3: sessions wanted before any conclusion
MIN_FILLS = 30               # ... and fills
_TOP_HOLDINGS = 10
_TOP_REASONS = 3


def _pct(x: float) -> str:
    return f"{x * 100:+.2f}%"


def _usd(x: float) -> str:
    return f"{'-' if x < 0 else ''}${abs(x):,.2f}"


def _holding(h: dict[str, Any]) -> dict[str, Any]:
    plan = h.get("plan") or {}
    stop, target, price = plan.get("stop_price"), plan.get("profit_target"), h["price"]
    return {"symbol": h["symbol"], "qty": h["qty"], "avg_cost": h["avg_cost"], "price": price,
            "value": h["value"], "pnl": h["pnl"], "pnl_pct": h["pnl_pct"], "weight": h["weight"],
            "stop_price": stop, "profit_target": target,
            "stop_gap_pct": (price / stop - 1.0) if stop else None,
            "thesis": plan.get("thesis")}


_REASON_KINDS = (          # (text the pipeline writes, what a person reads); anything else is shown as written
    ("quote spread", "買値と売値の差が広すぎる（無料データの気配）"),
    ("not even one whole share", "1 株の値段が、使ってよい金額を超えている"),
    ("no valid quote", "有効な気配値がない"),
    ("already held", "すでに持っているので、買い足さない"),
)


def _reason_kind(reason: str) -> str:
    """The same reason for different symbols, without the symbol and its numbers, so that it can be counted."""
    for marker, text in _REASON_KINDS:
        if marker in reason:
            return text
    return reason.split(":")[-1].strip()


def _learnings(rec: SessionRecord, detail: dict[str, Any], sessions: int, fills_total: int) -> list[str]:
    out = []
    if rec.stops_triggered:
        out.append(f"損切りが {rec.stops_triggered} 件、作動しました。")
    for x in detail.get("planned_exits", []):
        why = "利益の目標に届いたため" if x["why"] == "target" else "予定の保有期間が終わったため"
        out.append(f"{x['symbol']} を{why}、売りました。")
    if rec.decision_candidates:
        out.append(f"買いの提案 {rec.decision_candidates} 件のうち、疑う役が {rec.skeptic_vetoes} 件を止め、"
                   f"最終のリスク審査を通ったのは {rec.risk_passed} 件、約定は {rec.orders_filled} 件でした。")
    reasons = Counter(_reason_kind(r) for r in detail.get("no_trade_reasons", []))
    for reason, n in reasons.most_common(_TOP_REASONS):
        out.append(f"見送りの理由: {reason}（{n} 件）")
    if detail.get("data_warnings"):
        out.append(f"データの警告が {len(detail['data_warnings'])} 件ありました。")
    if sessions < MIN_SESSIONS or fills_total < MIN_FILLS:
        out.append(f"記録は {sessions} 営業日・約定 {fills_total} 件です。まだ少なく、利益が出るかどうかは判断できません。")
    return out


def _outlook(holdings: list[dict[str, Any]], sessions: int, fills_total: int, rec: SessionRecord,
             next_session: Optional[date]) -> list[str]:
    out = []
    if next_session is not None:
        out.append(f"次の取引日: {next_session.isoformat()}（米国時間）")
    for h in holdings:
        gap = h["stop_gap_pct"]
        if gap is not None and gap <= 0.03:
            out.append(f"{h['symbol']}: 損切りラインまであと {gap * 100:.1f}%。")
    if rec.risk_state != "NORMAL":
        out.append(f"リスクの状態が {rec.risk_state} です。人の確認が必要です。")
    out.append(f"検証は {sessions}/{MIN_SESSIONS} 営業日、約定 {fills_total}/{MIN_FILLS} 件。"
               f"両方がそろうまで、本番には進みません。")
    return out


def build_daily_summary(records: Sequence[SessionRecord], next_session: Optional[date] = None
                        ) -> Optional[dict[str, Any]]:
    """The summary of the latest recorded session, or None when nothing has been recorded yet."""
    if not records:
        return None
    recs = sorted(records, key=lambda r: r.session_date)
    rec = recs[-1]
    detail = json.loads(rec.detail_json)
    start = recs[0].equity - recs[0].day_pnl
    before = rec.equity - rec.day_pnl
    holdings = sorted((_holding(h) for h in detail.get("holdings") or []), key=lambda h: -h["weight"])
    fills_total = sum(r.orders_filled for r in recs)
    return {
        "session_date": rec.session_date, "sessions": len(recs), "min_sessions": MIN_SESSIONS,
        "fills_total": fills_total, "min_fills": MIN_FILLS,
        "equity": rec.equity, "cash": rec.cash, "start_equity": start,
        "day_pnl": rec.day_pnl, "day_pct": rec.day_pnl / before if before > 0 else 0.0,
        "total_pnl": rec.equity - start, "total_pct": rec.equity / start - 1.0 if start > 0 else 0.0,
        "max_drawdown": max(r.drawdown for r in recs), "risk_state": rec.risk_state,
        "fills": detail.get("fills", []), "stops_triggered": rec.stops_triggered,
        "holdings": holdings,
        "learnings": _learnings(rec, detail, len(recs), fills_total),
        "outlook": _outlook(holdings, len(recs), fills_total, rec, next_session),
    }


def render_text(s: dict[str, Any]) -> str:
    """The Discord message. Plain text, short enough for one webhook post."""
    lines = [
        f"【{s['session_date']} の結果】",
        f"今日 {_pct(s['day_pct'])}（{_usd(s['day_pnl'])}）／ 開始からの合計 {_pct(s['total_pct'])}（{_usd(s['total_pnl'])}）",
        f"総資産 {_usd(s['equity'])}（現金 {_usd(s['cash'])}）／ 最大の落ち込み {s['max_drawdown'] * 100:.2f}%",
    ]
    if s["fills"]:
        lines.append("今日の約定: " + "、".join(
            f"{f['symbol']} {'買い' if f['side'] == 'BUY' else '売り'} {f['qty']:g}株" for f in s["fills"][:5]))
    if s["holdings"]:
        lines.append("保有:")
        for h in s["holdings"][:_TOP_HOLDINGS]:
            lines.append(f"・{h['symbol']} {h['qty']:g}株 {_pct(h['pnl_pct'])}")
        if len(s["holdings"]) > _TOP_HOLDINGS:
            lines.append(f"・ほか {len(s['holdings']) - _TOP_HOLDINGS}銘柄（ダッシュボードで確認できます）")
    else:
        lines.append("保有: なし")
    if s["learnings"]:
        lines.append("今日わかったこと:")
        lines += [f"・{x}" for x in s["learnings"]]
    lines.append("これから:")
    lines += [f"・{x}" for x in s["outlook"]]
    return "\n".join(lines)

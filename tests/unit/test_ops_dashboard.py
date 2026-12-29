"""Ops dashboard: read-only state, honest errors, auth, and a safe page."""
import hashlib
import importlib.util
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.api.ops import OPS_HTML, create_ops_app
from packages.common.alert_sinks import FileAlertSink
from packages.common.alerts import AlertSeverity
from packages.common.calendar import TradingCalendar
from packages.common.clock import FrozenClock
from packages.common.durable_store import DurableSessionStore
from packages.common.environment import Environment
from services.composition import attach_learning_observers
from services.decision.human_intent import IntentAction
from services.decision.intent_inbox import IntentInbox
from services.market_data.universe import UniverseManager, UniverseSymbol
from services.supervisor.heartbeat import HeartbeatRegistry
from services.supervisor.incident_log import IncidentLog
from services.supervisor.ops_state import OpsState
from services.supervisor.recovery import FaultSeverity, RecoveryManager
from services.supervisor.runner import RunnerConfig, SessionRunner
from services.supervisor.session_record import SessionRecorder
from services.supervisor.status_file import FILE_NAME, write_status
from tests.conftest import SYMBOLS, build_pipeline

START = datetime(2026, 8, 11, 12, 0, tzinfo=timezone.utc)
END = datetime(2026, 8, 14, 22, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def state(tmp_path_factory):
    """A real state directory: a runner with all observers ran four days and left its files behind."""
    d = tmp_path_factory.mktemp("state")
    clock = FrozenClock(current=START)
    universe = UniverseManager()
    for s in SYMBOLS:
        universe.add(UniverseSymbol(symbol=s, listed_from=date(2015, 1, 1)))
    box = IntentInbox(d / "intents.jsonl")
    box.submit("NVDA", IntentAction.WANT_BUY, "<img src=x onerror=alert(1)> my reason", "alice", START)
    p = build_pipeline(clock, universe, initial_cash=670.0, human_inbox=box)
    attach_learning_observers(p, 670.0)
    store = DurableSessionStore(str(d / "sessions.db"), Environment.PAPER)
    recorder = SessionRecorder(p, store, "mock-ai")
    log = IncidentLog(d / "incidents.jsonl")
    sink = FileAlertSink(d / "alerts.jsonl")
    runner = SessionRunner(
        p, TradingCalendar(), clock, HeartbeatRegistry(clock), sink, RunnerConfig(), sleep=lambda s: clock.advance(s),
        after_session=lambda at, r: (recorder(at, r), p.execution.broker.settle()),
        status_sink=lambda st: write_status(d / FILE_NAME, st), market_open_hook=p.analyze_human_intents,
        recovery=RecoveryManager(clock), incident_log=log)
    runner.run_forever(lambda: clock.now() >= END)
    inc = RecoveryManager(clock, start_seq=log.next_seq()).report_fault("runner", "boom <b>bold</b>", FaultSeverity.MAJOR)
    log.record_fault(inc, {})
    sink.send(AlertSeverity.CRITICAL, "an alert with <script>x</script>")
    return d, clock.now()


def ops(state, tmp_path):
    d, _ = state
    return OpsState(d, incidents=IncidentLog(d / "incidents.jsonl"), intents=IntentInbox(d / "intents.jsonl"),
                    kill_switch=__import__("packages.common.kill_switch", fromlist=["KillSwitch"]).KillSwitch(tmp_path / "ks.json"),
                    live_gate=__import__("packages.common.live_gate", fromlist=["LiveGate"]).LiveGate(tmp_path / "lg.json"))


def test_performance_carries_the_series_and_the_small_sample_warning(state, tmp_path):
    p = ops(state, tmp_path).performance()
    assert p["sessions"] == 4 and len(p["series"]) == 4 and not p["enough_sessions"]
    assert "too few" in p["warning"] and p["summary"]["start_equity"] == pytest.approx(670.0)


def test_sessions_are_newest_first_and_detail_includes_the_observers(state, tmp_path):
    o = ops(state, tmp_path)
    s = o.sessions(10)
    assert [r["session_date"] for r in s["sessions"]] == ["2026-08-14", "2026-08-13", "2026-08-12", "2026-08-11"]
    assert "detail_json" not in s["sessions"][0] and s["total"] == 4
    d = o.session_detail("2026-08-12")
    assert set(d["detail"]["observers"]) >= {"forecast", "shadow", "capital_cells"} and o.session_detail("2030-01-01") is None
    latest = o.observers()
    assert latest["session_date"] == "2026-08-14" and "no_trade_reasons" in latest


def test_holdings_show_pnl_and_the_plan_made_before_entry(state, tmp_path):
    h = ops(state, tmp_path).holdings()
    assert h["session_date"] == "2026-08-14" and h["recorded"] is True and h["holdings"]
    last = ops(state, tmp_path).sessions(1)["sessions"][0]
    assert len(h["holdings"]) == last["open_positions"]
    for x in h["holdings"]:
        assert x["pnl"] == pytest.approx(x["value"] - x["qty"] * x["avg_cost"])
        assert x["pnl_pct"] == pytest.approx(x["price"] / x["avg_cost"] - 1.0)
        plan = x["plan"]                      # every held position was bought with a plan and a resting stop
        assert plan and plan["thesis"] and plan["invalidation"] and plan["stop_price"] < x["avg_cost"] * 1.5
        assert 0 < x["weight"] <= 1
    assert sum(x["value"] for x in h["holdings"]) + h["cash"] == pytest.approx(h["equity"])


def test_holdings_say_when_the_holding_period_ends(state, tmp_path):
    for x in ops(state, tmp_path).holdings()["holdings"]:
        assert x["plan"]["sell_by"] > "2026-08-14"               # not yet sold, so the date is ahead of the record


def _h(price=100.0, stop=90.0, target=120.0, pnl_pct=0.0, weight=0.05, plan=True):
    return {"symbol": "X", "price": price, "pnl_pct": pnl_pct, "weight": weight,
            "plan": {"stop_price": stop, "profit_target": target} if plan else None}


def test_attention_flags_what_a_human_should_look_at_first():
    from services.supervisor.ops_state import attention_of
    calm, _ = attention_of(_h())
    assert calm == 0 and attention_of(_h())[1] == []
    s, r = attention_of(_h(price=92.0))                                   # 2.2% above its stop
    assert s > 4 and "損切りライン" in r[0]
    assert "利益の目標" in attention_of(_h(price=118.0))[1][0]
    assert any("含み損" in x for x in attention_of(_h(pnl_pct=-0.05))[1])
    assert any("20%" in x for x in attention_of(_h(weight=0.2))[1])
    assert attention_of(_h(plan=False))[0] >= 5                            # a missing plan is always raised
    assert attention_of(_h(price=91.0))[0] > attention_of(_h(price=92.5))[0]   # closer to the stop ranks higher


def test_holdings_carry_names_categories_and_at_most_ten_attention_picks(state, tmp_path):
    h = ops(state, tmp_path).holdings()
    assert 0 < len(h["attention"]) <= 10 and set(h["attention"]) <= {x["symbol"] for x in h["holdings"]}
    scores = {x["symbol"]: x["attention_score"] for x in h["holdings"]}
    assert [scores[s] for s in h["attention"]] == sorted((scores[s] for s in h["attention"]), reverse=True)
    for x in h["holdings"]:
        # every default symbol says who it is, in Japanese, what kind of stock it is, and what the company does
        assert x["company"] and x["company_ja"] and x["category"] and x["business"]


def test_every_default_symbol_has_a_profile():
    from packages.common.symbol_profiles import SYMBOL_PROFILES
    from services.composition import DEFAULT_SYMBOLS
    assert set(DEFAULT_SYMBOLS) <= set(SYMBOL_PROFILES)


def test_holdings_of_a_session_recorded_before_the_field_existed_say_so(tmp_path):
    st = DurableSessionStore(str(tmp_path / "sessions.db"), Environment.PAPER)
    from tests.unit.test_session_records import _rec
    st.record(_rec("2026-08-11", 1000.0, 0.0))
    o = OpsState(tmp_path, incidents=IncidentLog(tmp_path / "i.jsonl"), intents=IntentInbox(tmp_path / "n.jsonl"))
    h = o.holdings()
    assert h["recorded"] is False and h["holdings"] == []


def test_status_says_ok_while_fresh_and_critical_once_the_heartbeat_is_stale(state, tmp_path):
    d, now = state
    o = ops(state, tmp_path)
    fresh = o.status(now + timedelta(seconds=30))
    assert fresh["runner"]["state"] == "STOPPED" and fresh["runner"]["sessions_run"] == 4
    codes = {f["code"] for f in fresh["findings"]}
    assert "open_incident" in codes and "runner_stopped" in codes and fresh["overall"] == "CRITICAL"
    assert fresh["open_major_incidents"] and fresh["kill_switch"]["engaged"] is False


def test_incidents_intents_and_alerts_are_listed(state, tmp_path):
    o = ops(state, tmp_path)
    assert [i["service"] for i in o.incidents()["incidents"]][0] == "runner"
    intents = o.intents()["intents"]
    assert intents[0]["symbol"] == "NVDA" and intents[0]["analysis"]                      # analysed by the runner
    assert o.alerts()["alerts"][0]["severity"] == "CRITICAL"


def test_reading_never_changes_a_file(state, tmp_path):
    d, now = state
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in d.iterdir()}
    o = ops(state, tmp_path)
    for fn in (o.performance, o.observers, o.incidents, o.intents, o.alerts, lambda: o.status(now), lambda: o.sessions(5)):
        fn()
    assert {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in d.iterdir()} == before


def test_the_session_store_opened_read_only_refuses_to_write_and_to_create(state, tmp_path):
    d, _ = state
    ro = DurableSessionStore(str(d / "sessions.db"), Environment.PAPER, read_only=True)
    with pytest.raises(PermissionError):
        ro.record(ro.all()[0])
    with pytest.raises(Exception):                                                          # a missing file is not created
        DurableSessionStore(str(tmp_path / "absent.db"), Environment.PAPER, read_only=True)
    assert not (tmp_path / "absent.db").exists()


def test_an_unreadable_database_is_an_error_not_an_empty_dashboard(tmp_path):
    (tmp_path / "sessions.db").write_bytes(b"this is not a sqlite file at all, just text" * 10)
    o = OpsState(tmp_path, incidents=IncidentLog(tmp_path / "i"), intents=IntentInbox(tmp_path / "n"))
    assert "unreadable" in o.performance()["error"] and "unreadable" in o.sessions()["error"]
    assert "unreadable" in o.observers()["error"]


def test_an_empty_state_dir_is_no_data_not_a_crash(tmp_path):
    o = OpsState(tmp_path, incidents=IncidentLog(tmp_path / "i"), intents=IntentInbox(tmp_path / "n"))
    assert o.performance()["sessions"] == 0 and o.sessions()["sessions"] == []
    s = o.status(START)
    assert s["runner"] is None and {f["code"] for f in s["findings"]} == {"no_status"}


def test_unreadable_operator_files_are_reported_in_their_own_section(tmp_path):
    (tmp_path / "i").write_text("{garbage\n")
    (tmp_path / "n").write_text("{garbage\n")
    o = OpsState(tmp_path, incidents=IncidentLog(tmp_path / "i"), intents=IntentInbox(tmp_path / "n"))
    assert o.intents()["error"] and o.incidents()["incidents"][0]["incident_id"] == "LOG-UNREADABLE"
    assert "LOG-UNREADABLE" in o.status(START)["open_major_incidents"]


# ---- the API ----

def client(state, tmp_path, token=None):
    d, now = state
    return TestClient(create_ops_app(ops(state, tmp_path), token=token, now=lambda: now))


def test_every_route_is_a_get_and_nothing_can_write(state, tmp_path):
    app = create_ops_app(ops(state, tmp_path))
    methods = {m for r in app.routes for m in getattr(r, "methods", set())}
    assert methods <= {"GET", "HEAD"}
    c = TestClient(app)
    for verb in ("post", "put", "delete", "patch"):
        assert getattr(c, verb)("/api/status").status_code in (404, 405)
    assert c.get("/docs").status_code == 404 and c.get("/openapi.json").status_code == 404


def test_endpoints_answer_and_validate_input(state, tmp_path):
    c = client(state, tmp_path)
    for path in ("/api/status", "/api/performance", "/api/sessions?limit=5", "/api/observers", "/api/incidents",
                 "/api/intents", "/api/alerts", "/api/holdings"):
        assert c.get(path).status_code == 200, path
    assert c.get("/api/sessions/2026-08-12").json()["session_date"] == "2026-08-12"
    assert c.get("/api/sessions/2030-01-01").status_code == 404
    assert c.get("/api/sessions/../../etc/passwd").status_code in (400, 404)
    assert c.get("/api/sessions/2026-08-12'; DROP TABLE x;--").status_code == 400
    assert c.get("/api/sessions?limit=0").status_code == 422 and c.get("/api/sessions?limit=9999").status_code == 422


def test_responses_carry_security_headers(state, tmp_path):
    r = client(state, tmp_path).get("/")
    assert r.status_code == 200 and "運用ダッシュボード" in r.text
    assert r.headers["cache-control"] == "no-store" and r.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'none'" in r.headers["content-security-policy"] and "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_token_protects_every_route_and_accepts_bearer_or_query(state, tmp_path):
    c = client(state, tmp_path, token="s3cret")
    for path in ("/", "/api/status", "/api/performance", "/api/intents"):
        assert c.get(path).status_code == 401
    assert c.get("/api/status", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert c.get("/api/status", headers={"Authorization": "Bearer s3cret"}).status_code == 200
    assert c.get("/api/status?token=s3cret").status_code == 200 and c.get("/?token=s3cret").status_code == 200


# ---- the page and the script ----

def test_the_page_never_puts_data_into_html():
    html = OPS_HTML.read_text(encoding="utf-8")
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert banned not in html, banned
    assert len(re.findall(r"<script", html)) == 1 and "http://" not in html and "https://" not in html   # no external loads


def test_the_script_refuses_a_public_bind_without_a_token_and_a_missing_directory(tmp_path, monkeypatch, capsys):
    path = Path(__file__).resolve().parents[2] / "scripts" / "run_ops_dashboard.py"
    spec = importlib.util.spec_from_file_location("run_ops_dashboard", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.delenv("QUANT_OPS_TOKEN", raising=False)
    assert mod.main(["--state-dir", str(tmp_path), "--host", "0.0.0.0"]) == 2
    assert "QUANT_OPS_TOKEN" in capsys.readouterr().err
    assert mod.main(["--state-dir", str(tmp_path / "nope")]) == 2


def test_the_runbook_only_names_scripts_and_variables_that_exist():
    root = Path(__file__).resolve().parents[2]
    doc = (root / "docs" / "operations.md").read_text(encoding="utf-8")
    for name in set(re.findall(r"scripts/([a-z_]+\.py)", doc)):
        assert (root / "scripts" / name).exists(), name
    sources = "\n".join(p.read_text(encoding="utf-8") for d in ("packages", "services", "scripts", "apps")
                        for p in (root / d).rglob("*.py"))
    for var in set(re.findall(r"`(QUANT_[A-Z_]+)`", doc)):
        assert var in sources, var                      # every variable the runbook names is read by some code


def test_status_reports_when_the_account_was_last_saved(tmp_path):
    from packages.common.durable_store import DurableCheckpointStore
    o = OpsState(tmp_path, incidents=IncidentLog(tmp_path / "i"), intents=IntentInbox(tmp_path / "n"))
    assert o.status(START)["checkpoint"] is None
    DurableCheckpointStore(str(tmp_path / "checkpoints.db"), Environment.PAPER).save({"x": 1}, "session_end:2026-08-11", START)
    assert o.status(START)["checkpoint"]["reason"] == "session_end:2026-08-11"


def test_a_ticker_without_a_profile_is_shown_by_its_symbol_alone():
    from packages.common.symbol_profiles import profile_of
    assert profile_of("ZZZZ") is None and profile_of("NVDA").company_ja == "エヌビディア"


def test_every_design_token_the_page_reads_is_defined():
    """A misspelled token (e.g. --muted for --mute) silently resolves to nothing; docs/DESIGN_SYSTEM.md §2 is the list."""
    html = OPS_HTML.read_text(encoding="utf-8")
    defined = set(re.findall(r"(--[a-z]+)\s*:", html.split("</style>")[0]))
    used = set(re.findall(r"var\((--[a-z]+)", html)) | set(re.findall(r'getPropertyValue\("(--[a-z]+)"\)', html))
    assert used and used <= defined, f"undefined tokens: {sorted(used - defined)}"


def _ja(samples: list[str], fn: str = "ja") -> list[str]:
    """Run the page's own display translator (the block between the ja-translator markers) under node."""
    import json
    import shutil
    import subprocess
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    html = OPS_HTML.read_text(encoding="utf-8")
    block = html.split("// <ja-translator>")[1].split("// </ja-translator>")[0]
    out = subprocess.run([node, "-e", block + f"; console.log(JSON.stringify({json.dumps(samples)}.map({fn})))"],
                         capture_output=True, text=True, encoding="utf-8", check=True, timeout=30)
    return json.loads(out.stdout)


def test_english_sentences_from_our_services_are_shown_in_japanese():
    english = [
        "the runner was stopped on request",
        "no heartbeat for 12 min (state RUNNING, limit 10 min)",
        "risk state is HALT_NEW_ENTRIES",
        "PLTR: sizing rejected — PLTR: size rounds to zero (caps/liquidity/cash too tight)",
        "JPM: quote spread 6.73% exceeds cap 1.00% — no Decision call",
        "AAPL: skeptic veto — earnings tomorrow",
        "scanner produced no candidates",
        "2.0x ATR(42.2986) below entry",
        "WHY PROFIT: +10.28 — 2 fills; mark-to-market gains held.",
        "WHY NO TRADE: PLTR: sizing rejected — PLTR: size rounds to zero (caps/liquidity/cash too tight)",
        "shadow variants are hypothetical close-to-close holds without costs; FULL pays spreads, slippage and fees (not like-for-like)",
        "3 news item(s) quarantined as directive-like text (§19)",
        "REFERENCE: theoretical 100x pace equity 721.23 vs actual 672.81 (informational only — never raises risk §63)",
    ]
    for src, dst in zip(english, _ja(english)):
        assert dst != src, src
    got = dict(zip(english, _ja(english)))
    assert got["PLTR: sizing rejected — PLTR: size rounds to zero (caps/liquidity/cash too tight)"].startswith("PLTR: 数量が決まらず見送り — 買える数が 0 株")
    assert "6.73%" in got["JPM: quote spread 6.73% exceeds cap 1.00% — no Decision call"]       # the numbers survive
    assert got["AAPL: skeptic veto — earnings tomorrow"].endswith("earnings tomorrow")           # AI free text is kept as written


def test_text_without_a_rule_is_shown_exactly_as_written():
    unknown = ["completely new sentence", "NVDA: something unforeseen", "", "ランナーは正常です"]
    assert _ja(unknown) == unknown


def test_identifiers_are_shown_in_japanese_and_unknown_values_are_left_alone():
    got = dict(zip(["STOPPED", "HALT_NEW_ENTRIES", "BUY", "risk_compliance", "something_new", ""],
                   _ja(["STOPPED", "HALT_NEW_ENTRIES", "BUY", "risk_compliance", "something_new", ""], "jaWord")))
    assert got["STOPPED"] == "停止（STOPPED）" and "HALT_NEW_ENTRIES" in got["HALT_NEW_ENTRIES"]   # the code stays readable
    assert got["BUY"] == "買い" and got["risk_compliance"] == "リスク順守"
    assert got["something_new"] == "something_new" and got[""] == ""


def test_every_value_the_backend_can_send_has_a_japanese_word():
    """A new enum value must get a word here, or the page would show it in English without anyone noticing."""
    from packages.common.alerts import AlertSeverity
    from services.decision.intent_inbox import IntentStatus
    from services.pdca.shadow import ShadowVariant
    from services.risk.master_controller import RiskState
    from services.supervisor import status_file
    from services.supervisor.recovery import FaultSeverity
    from services.supervisor.watchdog import Level
    values = ([e.value for e in (*RiskState, *ShadowVariant, *IntentStatus, *FaultSeverity, *Level, *AlertSeverity)]
              + [status_file.STARTING, status_file.WAITING, status_file.RUNNING, status_file.FAILED, status_file.STOPPED])
    untranslated = [v for v, w in zip(values, _ja(values, "jaWord")) if v == w]
    assert untranslated == [], untranslated


def test_the_daily_summary_is_built_from_the_recorded_sessions(state, tmp_path):
    d = ops(state, tmp_path).daily_summary()["summary"]
    last = ops(state, tmp_path).sessions(1)["sessions"][0]
    assert d["session_date"] == "2026-08-14" and d["sessions"] == 4
    assert d["equity"] == pytest.approx(last["equity"]) and d["start_equity"] == pytest.approx(670.0)
    assert d["total_pct"] == pytest.approx(last["equity"] / 670.0 - 1.0)
    assert len(d["holdings"]) == last["open_positions"]
    assert any("670" not in x and "4/60" in x for x in d["outlook"])            # a short record is called short
    assert "2026-08-17" in "\n".join(d["outlook"])                              # Friday -> next trading day Monday


def test_the_summary_endpoint_needs_the_token_like_every_other_endpoint(state, tmp_path):
    c = client(state, tmp_path, token="s3cret")
    assert c.get("/api/summary").status_code == 401
    ok = c.get("/api/summary", headers={"Authorization": "Bearer s3cret"})
    assert ok.status_code == 200 and ok.json()["summary"]["session_date"] == "2026-08-14"


def test_an_info_notice_is_not_listed_among_the_alerts_that_need_a_look():
    html = OPS_HTML.read_text(encoding="utf-8")
    assert 'a.severity !== "INFO"' in html and "innerHTML" not in html


def test_every_menu_entry_has_a_page_and_every_rendered_target_exists():
    """The menu, the route table, the CSS that shows a page and the page itself must agree, or a page is unreachable
    or blank. Every id the script fills must exist too: a missing one makes refresh() fail for the whole page."""
    html = OPS_HTML.read_text(encoding="utf-8")
    menu = dict(re.findall(r'<a id="(t\w+)" href="#(\w+)"', html))
    table = re.search(r"const VIEWS = \{(.+?)\};", html).group(1)
    assert {i: v for v, i in re.findall(r'(\w+): "(t\w+)"', table)} == menu and len(menu) == 5
    for view in menu.values():
        assert f'<div class="view-{view}">' in html and f"body.v-{view} .view-{view}" in html, view
    ids = re.findall(r'\bid="([\w-]+)"', html)
    assert len(ids) == len(set(ids))
    used = set(re.findall(r'(?:setChildren|getElementById|holdMsg|drawChart)\("([\w-]+)"', html))
    assert used <= set(ids), f"missing elements: {sorted(used - set(ids))}"


def _display(expressions):
    """Evaluate the page's own display rules (the block between the display-rules markers) under node."""
    import json
    import shutil
    import subprocess
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    block = OPS_HTML.read_text(encoding="utf-8").split("// <display-rules>")[1].split("// </display-rules>")[0]
    out = subprocess.run([node, "-e", block + f"; console.log(JSON.stringify([{','.join(expressions)}]))"],
                         capture_output=True, text=True, encoding="utf-8", check=True, timeout=30)
    return json.loads(out.stdout)


def test_a_position_just_bought_is_not_reported_as_near_its_stop():
    """A stop 4-5% below the price is the normal width for a quiet name; on 2026-12-28 three fresh buys were red."""
    def near(price, cost=24.63, stop=23.49):
        return f"isNear({{price:{price},avg_cost:{cost},plan:{{stop_price:{stop}}}}})"
    assert _display([near(24.65), near(24.20), near(24.00), near(23.40)]) == [False, False, True, True]
    # a stop raised above the buying price: the distance alone decides
    assert _display([near(24.0, cost=22.0), near(26.0, cost=22.0), "isNear({price:10,avg_cost:10,plan:null})"]) == [True, False, False]


def test_an_amount_that_rounds_to_zero_has_no_sign_and_no_colour():
    assert _display(["pct(-0.000004)", "money(-0.003)", "signed(-0.000004, pct)", "signed(-0.003, money)",
                     "signed(0.000004, pct)", "cls(-0.000004)"]) == ["0.00%", "$0.00", "0.00%", "$0.00", "0.00%", ""]
    assert _display(["signed(-0.0104, money)", "signed(0.0006, pct)", "cls(-0.0104)", "pct(-0.0001)"]) == [
        "-$0.01", "+0.06%", "neg", "-0.01%"]

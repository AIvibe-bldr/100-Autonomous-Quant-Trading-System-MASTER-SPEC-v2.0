"""`run_paper_runner.py --broker alpaca-paper`: the runner may only start against a broker account that is
exactly the account the books describe, and only on real data. Every refusal exits 2 before anything trades."""
import importlib.util
from pathlib import Path

import pytest

from packages.broker_adapters.alpaca import KEY_ENV, SECRET_ENV
from tests.unit.test_alpaca_broker import FakeAlpaca


def script():
    path = Path(__file__).resolve().parents[2] / "scripts" / "run_paper_runner.py"
    spec = importlib.util.spec_from_file_location("run_paper_runner", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def fake():
    f = FakeAlpaca()
    f.routes[("GET", "/v2/account")] = (200, {"cash": "670", "currency": "USD", "status": "ACTIVE", "multiplier": "1"})
    f.routes[("GET", "/v2/account/configurations")] = (200, {"max_margin_multiplier": "1", "no_shorting": True})
    f.routes[("GET", "/v2/positions")] = (200, [])
    f.routes[("GET", "/v2/orders")] = (200, [])
    yield f
    f.close()


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    monkeypatch.setenv(KEY_ENV, "PKTESTKEY123")
    monkeypatch.setenv(SECRET_ENV, "s3cret-value-xyz")
    monkeypatch.setenv("APCA_API_KEY_ID", "datakey")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "datasecret")


def run(mod, tmp_path, fake, *extra):
    return mod.main(["--state-dir", str(tmp_path / "s"), "--broker", "alpaca-paper", "--real-data",
                     "--alpaca-base-url", fake.url, *extra])


def test_a_real_broker_needs_real_data(tmp_path, capsys, fake):
    mod = script()
    code = mod.main(["--state-dir", str(tmp_path / "s"), "--broker", "alpaca-paper",
                     "--alpaca-base-url", fake.url])
    assert code == 2 and "--real-data" in capsys.readouterr().err
    assert not fake.requests                                           # it never even asked the broker


def test_missing_trading_keys_are_refused_without_naming_a_value(tmp_path, capsys, fake, monkeypatch):
    monkeypatch.delenv(KEY_ENV)
    mod = script()
    assert run(mod, tmp_path, fake) == 2
    err = capsys.readouterr().err
    assert KEY_ENV in err and "s3cret" not in err


def test_a_margin_or_shorting_account_is_refused(tmp_path, capsys, fake):
    fake.routes[("GET", "/v2/account/configurations")] = (200, {"max_margin_multiplier": "4", "no_shorting": False})
    assert run(script(), tmp_path, fake) == 2
    assert "max_margin_multiplier" in capsys.readouterr().err
    assert not fake.seen("PATCH", "/v2/account/configurations")        # the runner never changes the account


def test_a_new_account_is_refused_when_the_broker_cash_is_not_the_starting_cash(tmp_path, capsys, fake):
    fake.routes[("GET", "/v2/account")] = (200, {"cash": "100000", "currency": "USD", "status": "ACTIVE",
                                                "multiplier": "1"})
    assert run(script(), tmp_path, fake) == 2
    err = capsys.readouterr().err
    assert "100000.00" in err and "670.00" in err and "reset" in err.lower()


def test_a_new_account_is_refused_when_the_broker_still_holds_a_position(tmp_path, capsys, fake):
    fake.routes[("GET", "/v2/positions")] = (200, [{"symbol": "AAPL", "qty": "1", "avg_entry_price": "190"}])
    assert run(script(), tmp_path, fake) == 2
    assert "AAPL" in capsys.readouterr().err

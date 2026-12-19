"""The runner announces the day's summary as INFO, and a failure of that never stops the runner."""
import importlib.util
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from packages.common.alerts import AlertSeverity, LoggingAlertSink
from packages.common.calendar import TradingCalendar
from tests.unit.test_daily_summary import _rec

_spec = importlib.util.spec_from_file_location(
    "run_paper_runner", Path(__file__).resolve().parents[2] / "scripts" / "run_paper_runner.py")
runner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner)


class Capture:
    def __init__(self):
        self.sent = []

    def send(self, severity, message):
        self.sent.append((severity, message))


class Broken:
    def send(self, severity, message):
        raise RuntimeError("webhook down")


def test_the_summary_goes_out_as_info_not_as_a_warning():
    sink = Capture()
    runner.announce_daily_summary(sink, [_rec("2026-12-22", 670.0, 0.0)], TradingCalendar())
    assert [s for s, _ in sink.sent] == [AlertSeverity.INFO]
    assert "2026-12-22 の結果" in sink.sent[0][1] and "2026-12-23" in sink.sent[0][1]


def test_a_broken_sink_does_not_stop_the_runner():
    runner.announce_daily_summary(Broken(), [_rec("2026-12-22", 670.0, 0.0)], TradingCalendar())


def test_a_bad_record_is_logged_and_does_not_stop_the_runner(caplog):
    bad = _rec("2026-12-22", 670.0, 0.0)
    object.__setattr__(bad, "detail_json", "not json")
    with caplog.at_level(logging.ERROR, logger="quant.runner"):
        runner.announce_daily_summary(Capture(), [bad], TradingCalendar())
    assert "daily summary could not be built" in caplog.text


def test_info_is_logged_at_info_level(caplog):
    with caplog.at_level(logging.INFO, logger="quant.alerts"):
        LoggingAlertSink().send(AlertSeverity.INFO, "hello")
    assert caplog.records[0].levelno == logging.INFO

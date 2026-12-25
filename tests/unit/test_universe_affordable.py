"""The candidate list must contain names a small whole-share account can buy, and every name must carry a theme:
a symbol without one would escape the theme concentration cap (§38, §90)."""
from services.composition import DEFAULT_SYMBOLS, DEFAULT_THEMES


def test_every_candidate_has_a_theme_so_the_concentration_cap_applies():
    assert [s for s in DEFAULT_SYMBOLS if not DEFAULT_THEMES.get(s)] == []


def test_no_candidate_is_listed_twice():
    assert len(DEFAULT_SYMBOLS) == len(set(DEFAULT_SYMBOLS))


def test_a_session_over_the_full_list_completes_within_the_decision_cap(tmp_path):
    from datetime import date, datetime, timezone

    from packages.common.clock import FrozenClock
    from services.composition import build_paper_pipeline
    from services.market_data.universe import UniverseManager, UniverseSymbol
    clock = FrozenClock(current=datetime(2026, 8, 11, 15, 0, tzinfo=timezone.utc))
    universe = UniverseManager()
    for s in DEFAULT_SYMBOLS:
        universe.add(UniverseSymbol(symbol=s, listed_from=date(2015, 1, 1)))
    p = build_paper_pipeline(clock, universe, initial_cash=670.0)
    r = p.run_session(clock.now())
    assert r.scanned == len(DEFAULT_SYMBOLS)
    assert 0 < len(list(p.provenance.all())) <= p.max_new_positions * 3

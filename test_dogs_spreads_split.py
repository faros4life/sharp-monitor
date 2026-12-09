#!/usr/bin/env python3
"""DOGS spreads-only paper split (Peter, Dec 9: DOGS paused, spreads-only paper test). Pure: synthetic rows only.
The split must select exactly what the executor's DOGS rule selects, restricted to spreads, one play per game/side/line."""
import splits as s
import executor as ex


def row(t, game="A vs B", side="A", market="spread", line=4.5, am=105, nm=30000, book="kalshi", **kw):
    d = {"alerted_utc": t, "game": game, "side": side, "market": market, "line": line, "price_american": am,
         "new_money": nm, "book": book, "start_utc": "2026-12-10T00:00:00Z", "sharp_agree": [], "sharp_oppose": []}
    d.update(kw)
    return d


def sel(rows):
    keys = s.dogs_spread_keys(rows)
    return [r for r in rows if s._dogs_row_key(r) in keys]


def t_qualifying_spread_in_moneyline_out():
    a, b = row("2026-12-09T01:00:00Z"), row("2026-12-09T01:00:00Z", market="moneyline", line=None, game="C vs D", side="C")
    assert sel([a, b]) == [a]


def t_first_print_only():
    early = row("2026-12-09T01:00:00Z", nm=60000)          # first print does not qualify ...
    late = row("2026-12-09T02:00:00Z")                      # ... so the later qualifying print never counts
    assert sel([late, early]) == []


def t_money_band_and_price_and_tags():
    assert sel([row("2026-12-09T01:00:00Z", nm=24999)]) == []
    assert sel([row("2026-12-09T01:00:00Z", nm=50000)]) == []
    assert sel([row("2026-12-09T01:00:00Z", nm=25000)]) != []
    assert sel([row("2026-12-09T01:00:00Z", am=-102)]) == []
    assert sel([row("2026-12-09T01:00:00Z", sharp_agree=["x"])]) == []
    assert sel([row("2026-12-09T01:00:00Z", sharp_oppose=["x"])]) == []


def t_not_bettable_and_artifacts_skipped():
    g = row("2026-12-09T01:00:00Z", book="polymarket")      # global Polymarket is not the first print
    k = row("2026-12-09T02:00:00Z")
    assert sel([g, k]) == [k]
    art = row("2026-12-09T01:00:00Z", artifact=True)
    assert sel([art, k]) == [k]


def t_one_play_once_across_venues():
    k = row("2026-12-09T01:00:00Z", game="A vs B", side="Atlanta")
    n = row("2026-12-09T01:10:00Z", game="B @ A", side="Atlanta Hawks", book="novig")      # same game, side, line
    other_line = row("2026-12-09T01:20:00Z", game="B at A", side="Atlanta", book="prophetx", line=5.5)
    assert sel([k, n, other_line]) == [k, other_line]


def t_parity_with_executor_rule():
    cases = [row("2026-12-09T01:00:00Z", nm=nm, am=am, sharp_agree=sa)
             for nm in (24999, 25000, 49999, 50000) for am in (-101, 100, 150) for sa in ([], ["x"])]
    for c in cases:
        assert (s.dogs_spread_keys([c]) != set()) == ex.dogs_qualifies(c), c
    assert s.DOGS_NOT_BETTABLE == ex.DOGS_NOT_BETTABLE
    assert (ex.DOGS_MIN_MONEY, ex.DOGS_MAX_MONEY) == (25000.0, 50000.0)


def t_registered_paper_only():
    ids = {x[0]: x for x in s.LIQ}
    assert "dogs_spreads" in ids and ids["dogs_spreads"][2] == "scan" and ids["dogs_spreads"][5] == "units_flat"
    assert s.LIQ_START["dogs_spreads"] == "2026-12-09T12:15:00Z"
    import re   # the executor never reads this paper record
    assert not re.search(r"^\s*(import|from)\s+splits\b", open("executor.py").read(), re.M)


for f in (t_qualifying_spread_in_moneyline_out, t_first_print_only, t_money_band_and_price_and_tags,
          t_not_bettable_and_artifacts_skipped, t_one_play_once_across_venues, t_parity_with_executor_rule,
          t_registered_paper_only):
    f()
print("dogs spreads split tests: OK")

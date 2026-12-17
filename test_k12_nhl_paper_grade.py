#!/usr/bin/env python3
"""k12_nhl_paper_grade helpers on synthetic minute snapshots (no network)."""
import sys
import k12_nhl_paper_grade as G

OK, BAD = [], []


def ck(n, g, w):
    (OK if g == w else BAD).append(n)
    print(("  ok   " if g == w else "  FAIL ") + f"{n}: got {g!r} want {w!r}")


ev = {"home_team": "Calgary Flames", "away_team": "Tampa Bay Lightning", "bookmakers": [
    {"key": "pinnacle", "markets": [{"key": "spreads", "outcomes": [{"name": "Tampa Bay Lightning", "price": 120, "point": -1.5},
                                                                    {"name": "Calgary Flames", "price": -130, "point": 1.5}]}]},
    {"key": "novig", "markets": [{"key": "spreads", "outcomes": [{"name": "Tampa Bay Lightning", "price": 118, "point": -1.5}]}]},
    {"key": "kalshi", "markets": [{"key": "spreads", "outcomes": [{"name": "Tampa Bay Lightning", "price": 125, "point": -2.5}]}]}]}
ck("event matched by teams", G.find_event([ev], "Calgary vs Tampa Bay") is ev, True)
ck("side name resolved", G.side_name(ev, "Tampa Bay"), "Tampa Bay Lightning")
ck("novig quote at exact line", G.spread_quote(ev, "novig", "Tampa Bay Lightning", -1.5), 118)
ck("kalshi other line ignored", G.spread_quote(ev, "kalshi", "Tampa Bay Lightning", -1.5), None)
f = G.pin_fair(ev, "Tampa Bay Lightning", -1.5)
ck("pinnacle no-vig at our line", round(f, 4), round((1 / 2.2) / (1 / 2.2 + 1 / (1 + 100 / 130)), 4))
print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)

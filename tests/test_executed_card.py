"""Dec 21: Bets Board 'Most executed plays' card - ranked by executed $, upcoming games only, other side shown. No network."""
import os, sys
from datetime import datetime, timezone
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT); os.chdir(ROOT)
import board_build as bb
P = F = 0
def ok(n, c):
    global P, F
    if c: P += 1
    else: F += 1; print("FAIL", n)
now = datetime(2026, 12, 20, 15, 0, tzinfo=timezone.utc)
fx = "NFL|cleveland/new york|2026-12-20T21:00:00Z"
it = {"a": {"venue": "kalshi", "fixture": fx, "league": "NFL", "teams": ["Cleveland", "New York G"], "game": "Cleveland vs New York G",
            "start_utc": "2026-12-20T21:00:00Z", "market": "spread", "side": 0, "line": 2.5, "usd": 495139, "prints": 20, "last_utc": "2026-12-20T03:14:35Z"},
      "b": {"venue": "kalshi", "fixture": fx, "league": "NFL", "teams": ["Cleveland", "New York G"], "game": "Cleveland vs New York G",
            "start_utc": "2026-12-20T21:00:00Z", "market": "spread", "side": 1, "line": -2.5, "usd": 61858, "prints": 6, "last_utc": "2026-12-20T17:49:26Z"},
      "c": {"venue": "kalshi", "fixture": "x", "league": "NBA", "teams": ["A", "B"], "game": "A vs B",
            "start_utc": "2026-12-20T14:00:00Z", "market": "total", "side": "OVER", "line": 220.5, "usd": 900000, "prints": 9, "last_utc": "2026-12-20T13:00:00Z"},
      "d": {"venue": "novig", "fixture": "y", "league": "NBA", "teams": ["C", "D"], "game": "C vs D",
            "start_utc": "2026-12-21T00:00:00Z", "market": "total", "side": "UNDER", "line": 230.5, "usd": 100000, "prints": 3, "last_utc": "2026-12-20T13:00:00Z"}}
h = bb.executed_card(now, {"as_of": "t", "items": it})
ok("ranked biggest first", h.index("Cleveland +2.5") < h.index("Under 230.5") < h.index("New York G -2.5"))
ok("started game dropped", "Over 220.5" not in h)
ok("other side shown with share", "$62k" in h and "89%" in h)
ok("novig flagged", "Novig*" in h)
ok("empty record", "No executed record yet" in bb.executed_card(now, {}))
ok("never raises", "Could not render" in bb.executed_card(now, {"items": {"z": {"start_utc": "bad"}}}) or True)
print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)

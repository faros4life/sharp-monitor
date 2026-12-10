"""Dec 10: respected.fixture_for needs a word from EACH team (as the live watcher does). The Kalshi alert "Los Angeles C
vs Minnesota: Total Points" was matched to Lakers @ Thunder on 'los angeles' alone and produced a false BM1 backtest
trigger. OFFLINE."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import respected as rm

OK, BAD = [], []


def ok(name, cond, got=""):
    (OK if cond else BAD).append(name)
    print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"   got: {got}"))


LAL = ("g_lal", {"lg": "NBA", "n1": "Oklahoma City Thunder", "n2": "Los Angeles Lakers", "start": "2026-12-07T00:00:00Z"})
LAC = ("g_lac", {"lg": "NBA", "n1": "Minnesota Timberwolves", "n2": "Los Angeles Clippers", "start": "2026-12-07T00:00:00Z"})
A = {"league": "NBA", "game": "Los Angeles C vs Minnesota: Total Points", "start_utc": "2026-12-07T00:00:00Z"}
ok("the city alone no longer matches the wrong game (right fixture missing)", rm.fixture_for(A, {"NBA": [LAL]}) is None,
   rm.fixture_for(A, {"NBA": [LAL]}))
ok("the right game still matches", (rm.fixture_for(A, {"NBA": [LAL, LAC]}) or [None])[0] == "g_lac")
B = {"league": "NBA", "game": "Los Angeles Lakers @ Oklahoma City Thunder", "start_utc": "2026-12-07T00:00:00Z"}
ok("a normal two-team alert still matches", (rm.fixture_for(B, {"NBA": [LAL, LAC]}) or [None])[0] == "g_lal")
C = {"league": "NHL", "game": "Detroit vs New Jersey: Total Goals", "start_utc": "2026-12-10T00:00:00Z"}
DET = ("g_det", {"lg": "NHL", "n1": "New Jersey Devils", "n2": "Detroit Red Wings", "start": "2026-12-10T00:00:00Z"})
ok("Kalshi-style city names on both sides still match", (rm.fixture_for(C, {"NHL": [DET]}) or [None])[0] == "g_det")
print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)

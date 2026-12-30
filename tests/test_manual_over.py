"""Dec 30 (Peter): "When a game is over it should not block any new play on any trigger." No network."""
import os, sys
from datetime import datetime, timezone
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."); sys.path.insert(0, ROOT); os.chdir(ROOT)
import manual_over as mo, sharp_monitor as sm
bad = 0
def ok(n, c, x=""):
    global bad
    bad += not c; print(("ok   " if c else "FAIL ") + n, "" if c else x)
T = lambda n, loc, mas: {"names": {sm._norm(n)}, "loc": sm._norm(loc), "mascot": sm._norm(mas), "abbr": "", "pts": 100}
G = lambda st, done=True: {"done": done, "so": False, "start": st, "away": T("Golden State Warriors", "Golden State", "Warriors"), "home": T("Toronto Raptors", "Toronto", "Raptors")}
B = {}; CALLS = []
sm.espn_scoreboard = lambda lg, day, extra=None: CALLS.append((lg, day)) or B.get((lg, day), [])
NOW = datetime(2026, 12, 30, 17, tzinfo=timezone.utc)
note = lambda **k: {**{"sport": "NBA", "game": "Golden State Warriors @ Toronto Raptors", "bet": "Over 225.5 (+100)", "placed": "2026-12-18T15:56:00-05:00", "_sent": "2026-12-29T13:27:43Z"}, **k}
B[("NBA", "2026-12-18")] = [G("2026-12-19T00:00Z")]; B[("NBA", "2026-12-30")] = [G("2026-12-31T00:30Z", False)]
ok("re-sent note, game played Dec 18: over", mo.over(note(), NOW))
ok("a new bet on tonight's rematch is not over", not mo.over(note(placed="2026-12-30T10:00:00-05:00", _sent="2026-12-30T15:00:00Z"), NOW))
ok("home and away named the other way round", mo.over(note(game="Toronto Raptors vs Golden State Warriors"), NOW))
ok("bet placed in play: that game counts", mo.over(note(placed="2026-12-18T21:00:00-05:00"), NOW))
ok("bet placed after that game ended: not over", not mo.over(note(placed="2026-12-19T10:00:00-05:00", _sent="2026-12-19T15:00:00Z"), NOW))
ok("game still on: not over", not mo.over(note(), datetime(2026, 12, 19, 1, tzinfo=timezone.utc)) if B.update({("NBA", "2026-12-18"): [G("2026-12-19T00:00Z", False)]}) is None else 0)
B[("NBA", "2026-12-18")] = [G("2026-12-19T00:00Z")]
B[("NBA", "2026-12-18")] = [G("2026-12-19T00:00Z", False)]
ok("started the day before, no final read: over", mo.over(note(), datetime(2026, 12, 19, 15, tzinfo=timezone.utc)))
ok("the same evening it is still on: not over", not mo.over(note(), datetime(2026, 12, 19, 3, tzinfo=timezone.utc)))
ok("names that differ but both nicknames match", mo.over(note(game="GSW Warriors @ TOR Raptors"), NOW))
B[("NBA", "2026-12-18")] = [G("2026-12-19T00:00Z")]
ok("no time, no sport, one team, parlay: keeps blocking", not any(mo.over(n, NOW) for n in (note(placed=None, _sent=None), note(sport=None), note(game="Warriors"), note(game="2-leg parlay: Golden State Warriors @ Toronto Raptors"))))
ok("another game's teams: not over", not mo.over(note(game="Golden State Warriors @ Utah Jazz"), NOW))
CALLS.clear(); mo.over(note(game="A @ B"), NOW); ok("looks at the bet's own days only", len({d for _, d in CALLS}) == 5, CALLS)
a, b = note(), note(placed="2026-12-30T10:00:00-05:00", _sent="2026-12-30T15:00:00Z")
ok("only the finished one is dropped, order kept", mo.live_notes([a, b, a], NOW) == [b] and mo.live_notes([], NOW) == [] and mo.live_notes(None) is None)
sm.espn_scoreboard = lambda *a, **k: 1 / 0
ok("scores unreadable: every bet keeps blocking", mo.live_notes([a, b], NOW) == [a, b])
import executor as ex, board_move as bm, registry as rg
sm.espn_scoreboard = lambda lg, day, extra=None: B.get((lg, day), [])
rg.enabled = lambda: True; rg.manual_complete = lambda now=None: True; rg.manual_notes = lambda: [a]
class C(datetime):
    @classmethod
    def now(cls, tz=None): return NOW
mo.datetime = C; ex.MANUAL["ok"] = None
ok("executor lanes: finished game holds nothing, and the window still reads complete", ex.manual_holds(None) is True and ex.MANUAL_HELD == {}, ex.MANUAL_HELD)
ok("BM1 watcher: same", bm.manual_holds() == {})
rg.manual_notes = lambda: [b]; ex.MANUAL["ok"] = None
ok("an open bet still holds in both", ex.manual_holds(None) is True and ex.MANUAL_HELD and bm.manual_holds())
rg.manual_notes = lambda: None
ok("BM1 watcher: unreadable notes stay unreadable", bm.manual_holds() is None)
sys.exit(1 if bad else 0)

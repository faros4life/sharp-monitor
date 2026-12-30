"""Dec 30: a manual note re-sent days later must not move a finished bet to the teams' next game."""
import os, sys
from datetime import datetime, timezone
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import tracker_build as T
bad = 0
def ok(n, c, x=""):
    global bad
    bad += not c
    print("ok  " if c else "FAIL", n, "" if c else x)
S = "2026-12-29T13:27:43Z"
P = T.note_placed
ok("re-send: the original time is used", P({"placed": "2026-12-18T15:56:00-05:00"}, S) == "2026-12-18T20:56:00Z", P({"placed": "2026-12-18T15:56:00-05:00"}, S))
ok("no placed / unreadable / later than the email: the send time, as before", all(P(d, S) == S for d in ({}, {"placed": "noon"}, {"placed": "2026-12-30T00:00:00Z"})))
ok("bare date is that day in ET", P({"placed": "2026-12-11"}, S) == "2026-12-11T17:00:00Z", P({"placed": "2026-12-11"}, S))
def N(bet, book="Hard Rock", game="Golden State Warriors @ Toronto Raptors", placed="2026-12-18T20:56:00Z", src="BM1", lg="NBA", sent=S):
    return {"id": T.man_id(book, game, bet), "book": book, "game": game, "bet": bet, "league": lg, "price": T.note_price(bet), "stake": 100.0,
            "to_pay": 200.0, "placed": placed, "_sent": sent, "_src": src, "source": "Peter (Hard Rock note)"}
old, new = N("Over 225.5"), N("Over 225.5 (+100)")
B = {old["id"]: {**old, "price": None, "result": "W"}, new["id"]: {**new, "open": True}}
m = T.man_resends(B, [dict(new)])
ok("odds added on a re-send: same row, wrong copy gone", [x["id"] for x in m] == [old["id"]] and list(B) == [old["id"]], (m, B))
B = {old["id"]: {**old, "price": None}}
fresh = {**new, "_sent": "2026-12-18T21:00:00Z"}
ok("a note sent when the bet was made is untouched", T.man_resends(B, [fresh]) == [fresh] and len(B) == 1)
bot = N("Over 66.5 (-115)", "ProphetX", "Memphis Tigers @ Navy Midshipmen", "2026-11-21T13:51:00Z", "Bot (Lane 1)", "NCAAF")
B = {bot["id"]: dict(bot)}
ok("a re-sent BOT fill is not Peter's bet", T.man_resends(B, [bot]) == [] and not B)
def G(start, a=(110, 120), final=True):
    t = lambda n, h, s: {"home": h, "names": n, "toks": T.toks(n), "abbr": "", "score": s, "short": n, "full": n}
    return {"league": "NBA", "id": start, "start": start, "teams": [t("Golden State Warriors", False, a[0]), t("Toronto Raptors", True, a[1])],
            "state": "post" if final else "pre", "detail": "", "final": final, "period": 4, "clock": ""}
one, two = G("2026-12-19T00:00Z"), G("2026-12-31T00:30Z", (0, 0), False)
r = {**new, "game_start": "2026-12-31T00:30Z", "open": True, "placed": S}
B = {new["id"]: r}
calls = []
def fetch(days, leagues=None):
    calls.append(1); return [two, one]
g, mv = T.heal_pins(B, [new], fetch)
ok("moved bet goes back to its own game", mv == 1 and r["game_start"] == one["start"] and r["placed"] == new["placed"], r)
ok("and the final score grades it", T.match_game(r, g) is one and T.read_status(r, one)[1] == "W")
T.heal_pins(B, [new], fetch)
ok("checked once, not every build", len(calls) == 1, calls)
r2 = {**new, "game_start": one["start"], "result": "W", "profit": 5.0, "site": False}
ok("a correct grade is never touched", T.heal_pins({new["id"]: r2}, [new], fetch)[1] == 0 and r2["result"] == "W" and r2["profit"] == 5.0)
r3 = {**new, "game_start": two["start"], "result": "L", "profit": -5.0, "site": False}
T.heal_pins({new["id"]: r3}, [new], fetch)
ok("a grade taken from the wrong game is dropped", "result" not in r3 and r3["game_start"] == one["start"])
r4 = {**new, "game_start": two["start"]}
ok("no game found: left alone", T.heal_pins({new["id"]: r4}, [new], lambda d, leagues=None: [])[1] == 0 and r4["game_start"] == two["start"])
a, b = N("Under 51 (-110)", sent="2026-12-18T21:00:00Z"), {**N("Under 51 (-110)"), "stake": 330.0}
ok("a later correction still wins", T.man_collapse([b, a])[0]["stake"] == 330.0)
sys.exit(1 if bad else 0)

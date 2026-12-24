"""Dec 24: unrecognised Novig codes are named by the home-first order only when the whole board proves that order."""
import os, sys
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."); sys.path.insert(0, ROOT); os.chdir(ROOT)
import book_check as bc, exec_evidence as e, liquidity_monitor as lm
f = 0
def ok(n, c, x=""):
    global f
    f += not c; print(("ok   " if c else "FAIL ") + n, "" if c else x)
SP = next(k for k, v in bc.N_MKT.items() if v == "spread"); LG = next(k for k, v in lm.N_LEAGUE.items() if v == "NCAAF"); NF = next(k for k, v in lm.N_LEAGUE.items() if v == "NFL")
def board(n, flip=0):
    evs = [{"eventId": "x", "league": LG, "description": "Marshall @ Central Michigan"}]; m = {"x": [{"marketType": SP, "outcomes": [{"name": "CMU -3.5"}, {"name": "MRSH +3.5"}]}]}
    for i in range(n):
        evs.append({"eventId": i, "league": NF, "description": "Cleveland Browns @ Baltimore Ravens"})
        o = [{"name": "Baltimore Ravens -3.5"}, {"name": "Cleveland Browns +3.5"}]
        m[i] = [{"marketType": SP, "outcomes": o[::-1] if i < flip else o}]
    return evs, m
evs, m = board(40); r = e.name_novig_sides(evs, m); names = [o["name"] for o in m["x"][0]["outcomes"]]
ok("codes named home first, numbers kept", r == (1, 40, 0) and names == ["Central Michigan -3.5", "Marshall +3.5"], (r, names))
T = ("Marshall", "Central Michigan"); ok("now read on the right side", [lm.team_side(n, T, "NCAAF") for n in names] == [1, 0])
ok("recognised names untouched", m[0][0]["outcomes"][0]["name"] == "Baltimore Ravens -3.5")
for n, fl, why in ((40, 1, "one exception on the board: nothing renamed"), (10, 0, "too few to prove the order: nothing renamed")):
    evs, m = board(n, fl); e.name_novig_sides(evs, m); ok(why, m["x"][0]["outcomes"][0]["name"] == "CMU -3.5")
sys.exit(1 if f else 0)

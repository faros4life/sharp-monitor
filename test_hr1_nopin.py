#!/usr/bin/env python3
"""Hermetic checks for hr1_nopin_test: sizing, walk direction, and that the pre-registration is in the docstring."""
import hr1_nopin_test as t

fails = 0


def check(name, ok):
    global fails
    print(("ok   " if ok else "FAIL ") + name)
    fails += 0 if ok else 1


check("minus money risks to win 1u (win)", t.play_units(-110, "W") == (1.0, 1.1))
check("minus money loss = -risk", t.play_units(-110, "L") == (-1.1, 1.1))
check("plus money risks 1u, wins price/100", t.play_units(150, "W") == (1.5, 1.0))
check("push is 0u", t.play_units(-105, "P")[0] == 0.0)
s = t.roi_stats([{"u": 1.0, "risk": 1.1, "res": "W"}, {"u": -1.1, "risk": 1.1, "res": "L"}])
check("roi sums units over risk", abs(s["roi"] - 100 * (-0.1) / 2.2) < 1e-9 and s["n"] == 2)
check("fair at own line has no walk", abs(t.under_fair(140.5, (140.5, 0.45, 1.9)) - 0.55) < 1e-9)
check("docstring pre-registers rule", all(k in t.__doc__ for k in ("PRE-REGISTERED", "JUDGE", "VERDICT RULE", "seed 1214")))
check("constants as registered", (t.MIN_GAP, t.MIN_BOOKS, t.MIN_LEAD, t.WORLDS, t.SEED, t.MIN_GAMES) == (0.5, 2, 60, 200, 1214, 30))
print(f"{fails} failed")
raise SystemExit(1 if fails else 0)

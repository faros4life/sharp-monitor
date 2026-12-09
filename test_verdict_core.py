#!/usr/bin/env python3
"""verdict_core implements the Nov 29 approved specification, sections 1-4. OFFLINE, synthetic data."""
import math
import sys
from statistics import NormalDist

import verdict_core as V

OK, BAD = [], []


def ck(n, g, w):
    (OK if g == w else BAD).append(n)
    print(("  ok   " if g == w else "  FAIL ") + f"{n}: got {g!r} want {w!r}")


def day(i):
    return f"2026-10-{1 + (i % 28):02d}" if i < 28 else f"2026-11-{1 + (i % 28):02d}"


def plays(units_list, clv=None, league=None, start=0, days_spread=True):
    out = []
    for i, u in enumerate(units_list):
        k = start + i
        p = {"game": f"g{k}", "day_et": day(k // 2) if days_spread else "2026-11-01",
             "ts": f"2026-{10 + (k // 300)}-{k:05d}", "units": u, "league": (league[i] if league else "NBA"),
             "venue": "prophetx", "market": "total", "lead_min": 300}
        if clv is not None:
            p["clv"] = clv[i] if isinstance(clv, list) else clv
        out.append(p)
    return out


print("1. sample unit: a game counts once")
two_legs = [{"game": "g1", "day_et": "2026-11-01", "ts": "a", "units": 0.5},
            {"game": "g1", "day_et": "2026-11-01", "ts": "b", "units": 0.3}]
o, _x = V.collapse_games(two_legs)
ck("two legs on one game -> one observation, units summed", (len(o), round(o[0]["units"], 2)), (1, 0.8))

print("2. interval")
m, lo, hi = V.clustered_mean_ci([1, -1, 1, -1], ["d1", "d1", "d2", "d2"])
ck("mean of a balanced sample is 0", round(m, 6), 0.0)
ck("one cluster carries no interval", V.clustered_mean_ci([1, 2, 3], ["d", "d", "d"])[1:], (None, None))
ck("Bonferroni m=3 uses the 98.33% critical value", round(V._z(1 - 0.05 / 3), 3), round(NormalDist().inv_cdf(1 - 0.05 / 6), 3))
a = V.clustered_mean_ci([1, 1, -1, -1], ["d1", "d1", "d2", "d2"])
b = V.clustered_mean_ci([1, -1, 1, -1], ["d1", "d1", "d2", "d2"])
ck("plays that move together within a day widen the interval", (a[2] - a[1]) > (b[2] - b[1]), True)

print("3. KILL and PROVEN")
loser = plays([-1.0 if i % 5 else 0.9 for i in range(60)])
ck("60 games, clearly losing -> KILL", V.verdict(loser)["label"], "KILL")
winner = plays([0.95 if i % 4 else -1.0 for i in range(60)], clv=1.5)
r = V.verdict(winner)
ck("60 games, clearly winning, CLV cleared -> PROVEN", (r["label"], r["clv"]["state"]), ("PROVEN", "CLEARED"))
ck("49 games is never a verdict", V.verdict(plays([0.95] * 49, clv=1.5))["label"], "UNPROVEN")
ck("a single ET day cannot be PROVEN", V.verdict(plays([0.95] * 60, clv=1.5, days_spread=False))["label"], "UNPROVEN")
big_m = V.verdict(winner, m=500)
ck("a large family widens the Bonferroni interval", big_m["bonf"]["lo"] < r["bonf"]["lo"], True)

print("4. CLV leg")
thin = plays([0.95 if i % 4 else -1.0 for i in range(60)], clv=[1.5 if i < 40 else None for i in range(60)])
rt = V.verdict(thin)
ck("40 certified (< 50): CLV OPEN, and since Dec 9 ROI decides -> PROVEN", (rt["clv"]["state"], rt["label"]), ("OPEN", "PROVEN"))
neg = plays([0.95 if i % 4 else -1.0 for i in range(60)], clv=[-3.0 + (0.5 if i % 2 else -0.5) for i in range(60)])
rn = V.verdict(neg)
ck("negative CLV: BLOCK raises INVESTIGATE but no longer stops PROVEN (Peter, Dec 9: ROI decides)",
   (rn["clv"]["state"], "INVESTIGATE" in rn["flags"], rn["label"]), ("BLOCK", True, "PROVEN"))
xs = plays([0.95 if i % 4 else -1.0 for i in range(60)], clv=1.5)
for i, o in enumerate(xs):
    o["xclv"] = 2.0 if i % 2 else 1.0
rx = V.verdict(xs)
ck("exchange-close CLV is carried per game and reported, n and mean", (rx["xclv"]["n"], round(rx["xclv"]["mean"], 2)), (60, 1.5))
ck("certified CLV pairs (venue, clv) are exposed for the venue baseline", len(rx["cert"]), 60)
ck("a losing trigger with positive CLV is still KILL - CLV never rescues", V.verdict(plays([-1.0 if i % 5 else 0.9 for i in range(60)], clv=3.0))["label"], "KILL")
ck("negative CLV alone never KILLs a winning trigger", rn["label"] != "KILL", True)
lg = ["NFL" if i % 3 == 0 else "NBA" for i in range(60)]
skew = plays([0.5] * 60, clv=[1.0 if lg[i] == "NBA" else (1.0 if i < 6 else None) for i in range(60)], league=lg)
rep, why = V.representative(V.collapse_games(skew)[0])
ck("an NFL group of 33% with 2 certified is not representative", (rep, any("league=NFL" in w for w in why)), (False, True))

print("5. reweighting corrects a skewed certified sample")
mix = []
for i in range(100):
    g = "A" if i < 50 else "B"
    certified = (i < 40) if g == "A" else (i >= 90)          # A: 40/50 certified, B: 10/50
    mix.append({"game": f"m{i}", "day_et": day(i), "ts": f"{i:05d}", "units": 0.0, "league": g,
                "venue": "v", "market": "total", "lead_band": "3-12h", "clv": (2.0 if g == "A" else -2.0) if certified else None})
w = V.rake(mix)
cert = [o for o in mix if o["clv"] is not None]
raw = sum(o["clv"] for o in cert) / len(cert)
rk = sum(wi * o["clv"] for wi, o in zip(w, cert)) / sum(w)
ck("unweighted certified CLV is biased toward A (+1.2)", round(raw, 2), 1.2)
ck("raked to the 50/50 mix it is 0", round(rk, 6), 0.0)

print("6. halves")
first_bad = plays([-0.3] * 60 + [1.2] * 60, clv=1.5)
rh = V.verdict(first_bad)
ck("120 games with a losing first half -> halves FAIL, not PROVEN", (rh["halves"]["state"], rh["label"] != "PROVEN"), ("FAIL", True))
small = plays([-0.2] * 36 + [1.6] * 34, clv=1.5)
rs = V.verdict(small)
ck("70 games with a losing half -> a FLAG only", (rs["halves"]["state"], "HALVES" in rs["flags"]), ("FLAG", True))
ck("...and the flag alone does not block PROVEN", rs["label"], "PROVEN")
ck("exactly 100 makes the halves binding", V.halves(V.collapse_games(plays([-0.1] * 50 + [1.0] * 50))[0])[0], "FAIL")
ck("99 keeps it a flag", V.halves(V.collapse_games(plays([-0.1] * 49 + [1.0] * 50))[0])[0], "FLAG")

print("7. forward sample and windows")
early = plays([-1.0] * 60, start=0)
late = plays([0.95 if i % 4 else -1.0 for i in range(60)], clv=1.5, start=1000)
fs = late[0]["ts"]
ck("in-sample plays before the forward start never count", V.verdict(early + late, forward_start=fs)["n"], 60)
wn = V.verdict(late)["windows"]
ck("window sizes ALL/L50/L20/H1/H2", tuple(wn[k]["n"] for k in ("ALL", "L50", "L20", "H1", "H2")), (60, 50, 20, 30, 30))
ck("lead bands", (V.lead_band(120), V.lead_band(400), V.lead_band(900), V.lead_band(None)), ("<3h", "3-12h", ">12h", "unknown"))

print("9. ten-day floor (Peter, Nov 29)")
nine = plays([0.95 if i % 4 else -1.0 for i in range(60)], clv=1.5)
for i, p in enumerate(nine):
    p["day_et"] = f"2026-11-{1 + (i % 9):02d}"
ck("a winning sample over 9 days stays UNPROVEN", V.verdict(nine)["label"], "UNPROVEN")
for i, p in enumerate(nine):
    p["day_et"] = f"2026-11-{1 + (i % 10):02d}"
ck("the same sample over 10 days can be PROVEN", V.verdict(nine)["label"], "PROVEN")
lose9 = plays([-1.0 if i % 5 else 0.9 for i in range(60)])
for i, p in enumerate(lose9):
    p["day_et"] = f"2026-11-{1 + (i % 3):02d}"
ck("the floor never blocks a KILL (3 days)", V.verdict(lose9)["label"], "KILL")

print("8. independent review regressions (Nov 29)")
nots = [dict(p, ts=None) for p in plays([-1.0] * 60, start=0)]
late2 = plays([0.95 if i % 4 else -1.0 for i in range(60)], clv=1.5, start=1000)
rv = V.verdict(nots + late2, forward_start=late2[0]["ts"])
ck("R1: plays with no timestamp never pass the forward filter", (rv["n"], rv["label"], rv["excluded"]["no_timestamp"]), (60, "PROVEN", 60))
ug = plays([0.95] * 30, clv=1.5) + [dict(p, units=None) for p in plays([0.0] * 40, start=500)]
ru = V.verdict(ug)
ck("R2: ungraded plays are excluded, not pushes", (ru["n"], ru["label"], ru["excluded"]["ungraded"]), (30, "UNPROVEN", 40))
mixr = []
for i in range(100):
    g = "A" if i < 50 else ("B" if i < 91 else "C")
    mixr.append({"game": f"r{i}", "day_et": day(i), "ts": f"{i:05d}", "units": 0.0, "league": g, "venue": "v",
                 "market": "total", "lead_band": "3-12h", "clv": {"A": 1.0, "B": -1.0, "C": -20.0}[g]})
wr = V.rake(mixr)
est = sum(w * o["clv"] for w, o in zip(wr, mixr)) / sum(wr)
ck("R3: a 9% group with bad CLV is NOT reweighted away (true mix -1.71)", round(est, 2), -1.71)
span = [{"game": "s1", "day_et": "2026-11-01", "ts": "a1", "units": -1.0},
        {"game": "s1", "day_et": "2026-11-02", "ts": "z9", "units": 1.0}]
ck("R4: a game that began in-sample is in-sample whole", V.verdict(span, forward_start="m")["n"], 0)
ooo = [{"game": "q", "day_et": "2026-11-02", "ts": "b", "units": 0.1, "league": "NBA", "lead_min": 900},
       {"game": "q", "day_et": "2026-11-01", "ts": "a", "units": 0.1, "league": "NFL", "lead_min": 100}]
q = V.collapse_games(ooo)[0][0]
ck("R5: strata come from the earliest leg, with its day", (q["league"], q["lead_band"], q["day_et"]), ("NFL", "<3h", "2026-11-01"))

print(f"\nPASS {len(OK)}   FAIL {len(BAD)}")
for x in BAD:
    print("  FAILED: " + x)
sys.exit(1 if BAD else 0)

#!/usr/bin/env python3
"""TWIN registration Dec 20 (research/REGISTRATION_2026-12-20_twin.md): incremental test (TWIN vs matched
single-exchange) and diagnostics 1-3 on this season's depth alerts. Units and counts only."""
import collections, json, math, statistics as st
import liquidity_monitor as lm
import twin_money as tw

def load():
    A = json.load(open("liquidity/alerts.json")); A = A if isinstance(A, list) else A.get("alerts", [])
    R = []
    for a in A:
        if a.get("league") != "NFL" or a.get("artifact") or not a.get("teams") or a.get("side") is None \
           or not a.get("start_utc") or a["alerted_utc"] >= a["start_utc"] or (a.get("new_money") or 0) < 25e3:
            continue
        b = tw.as_index(a)
        if b: R.append(b)
    return sorted(R, key=lambda a: a["alerted_utc"])

def groups(R):
    gs = []
    for a in R:
        for g in gs:
            r = g["rep"]
            if r["market"] != a["market"]: continue
            how = lm.same_game(r, a)
            if how and lm.same_side(r, a, how):
                g["rows"].append(a); break
        else:
            gs.append({"rep": a, "rows": [a]})
    return gs

def signals(R):
    twin, single = [], []
    for g in groups(R):
        best, hit = {}, None
        for a in g["rows"]:
            best[a["book"]] = max(best.get(a["book"], 0), a["new_money"])
            v = sorted(best.values(), reverse=True)
            if hit is None and v[0] >= 50e3: hit = a
            if len(v) >= 2 and v[0] >= 50e3 and v[1] >= 25e3:
                twin.append({"rep": g["rep"], "at": a, "first_utc": g["rows"][0]["alerted_utc"]}); break
        else:
            if hit and len(best) == 1:
                single.append({"rep": g["rep"], "at": hit, "first_utc": g["rows"][0]["alerted_utc"]})
    return tw.first_per_game(twin), tw.first_per_game(single)

def u(a):
    p, r = a.get("best_price"), a.get("result")
    if not p or not 0 < p < 1 or r not in ("W", "L", "P"): return None
    return 1/p - 1 if r == "W" else -1.0 if r == "L" else 0.0

def pband(p):
    return "-300 & shorter" if p >= .75 else "-299 to -150" if p >= .6 else "-149 to +100" if p >= .5 else "plus money"

def lband(c):
    h = (tw.ts(c["at"]["start_utc"]) - tw.ts(c["first_utc"])) / 3600
    return "0-4h" if h < 4 else "4-12h" if h < 12 else "12-24h" if h < 24 else "24-48h" if h < 48 else "48h+"

def cell(c): return (c["at"]["market"], pband(c["at"]["best_price"]), lband(c))

def fmt(xs):
    if not xs: return "0"
    se = st.stdev(xs)/math.sqrt(len(xs)) if len(xs) > 1 else 0
    return f"{len(xs)} {sum(x>0 for x in xs)}-{sum(x<0 for x in xs)} {sum(xs):+.2f}u {100*st.mean(xs):+.1f}%±{100*se:.1f}"

T, S = signals(load())
T = [c for c in T if u(c["at"]) is not None]; S = [c for c in S if u(c["at"]) is not None]
print("graded TWIN", len(T), "| graded SINGLE", len(S))
print("ALL   TWIN", fmt([u(c["at"]) for c in T]), "| SINGLE", fmt([u(c["at"]) for c in S]))
for name, f in (("market", lambda c: c["at"]["market"]), ("price", lambda c: pband(c["at"]["best_price"])), ("lead", lband)):
    print(f"-- by {name}")
    for k in sorted({f(c) for c in T + S}):
        print(f"  {k:16s} TWIN {fmt([u(c['at']) for c in T if f(c)==k]):32s} SINGLE {fmt([u(c['at']) for c in S if f(c)==k])}")
# matched: single ROI re-weighted to TWIN's cell mix, cells with both
sc = collections.defaultdict(list); [sc[cell(c)].append(u(c["at"])) for c in S]
tc = collections.defaultdict(list); [tc[cell(c)].append(u(c["at"])) for c in T]
both = [k for k in tc if sc.get(k)]
nt = sum(len(tc[k]) for k in both)
tw_roi = sum(sum(tc[k]) for k in both)/nt if nt else 0
sg_roi = sum(len(tc[k])*st.mean(sc[k]) for k in both)/nt if nt else 0
print(f"-- MATCHED (market x price x lead): TWIN bets in cells with singles {nt} of {len(T)}; TWIN {100*tw_roi:+.1f}% vs matched SINGLE {100*sg_roi:+.1f}% -> second exchange adds {100*(tw_roi-sg_roi):+.1f} pts")
print("-- 12-24h only, matched")
b12 = [k for k in both if k[2]=="12-24h"]; n12 = sum(len(tc[k]) for k in b12)
if n12:
    print(f"   TWIN {n12} bets {100*sum(sum(tc[k]) for k in b12)/n12:+.1f}% vs SINGLE {100*sum(len(tc[k])*st.mean(sc[k]) for k in b12)/n12:+.1f}% (singles in those cells: {sum(len(sc[k]) for k in b12)})")

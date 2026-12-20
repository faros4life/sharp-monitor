"""Dec 20 (Peter via Muse, Denver @ Las Vegas Under 46.5): standing depth on every line - conditions A/B, three money
records kept apart, consolidation by game+market+direction, Pinnacle distance, first-crossing dedupe, board card, and
that every existing job (LIQ_ALL_LINES unset) is unchanged. No network."""
import os, subprocess, sys
from datetime import datetime, timezone
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT); os.chdir(ROOT)
P = F = 0
def ok(name, cond):
    global P, F
    if cond: P += 1
    else: F += 1; print("FAIL", name)

# existing jobs: flag off by default, main-line behaviour untouched
env = {k: v for k, v in os.environ.items() if k != "LIQ_ALL_LINES"}
out = subprocess.run([sys.executable, "-c", "import liquidity_monitor as lm; print(lm.ALL_LINES)"], env=env,
                     capture_output=True, text=True).stdout.strip()
ok("monitor default is main lines only", out == "False")

import standing_depth as sd
import board_build as bb
ok("standing job turns all lines on", sd.lm.ALL_LINES is True)

NOW = datetime(2026, 12, 20, 18, 0, tzinfo=timezone.utc).timestamp()
START = NOW + 4 * 3600
T = ["Denver Broncos", "Las Vegas Raiders"]
G = [{"league": "NFL", "teams": T, "start": START, "date": "2026-12-20",
      "pin": {"t": {"Over": [44.5, -105], "Under": [44.5, -105]}, "s": {"Denver Broncos": [-7.0, -105], "Las Vegas Raiders": [7.0, -105]}}}]
def row(book, market, side, line, dep, price=0.56, start=START, teams=T):
    return {"book": book, "league": "NFL", "date": "2026-12-20", "teams": list(teams), "market": market, "side": side,
            "line": line, "depth": dep, "price": price, "start": start, "ex_stats": {"volume_24h": 1000}}

rows = [row("kalshi", "total", "UNDER", 46.5, 236081), row("prophetx", "total", "UNDER", 46.5, 40063),
        row("kalshi", "total", "UNDER", 44.5, 60000), row("novig", "total", "UNDER", 44.5, 90000),
        row("prophetx", "total", "UNDER", 44.5, 95000),                       # B only: 245k? no -> 245000 < 250000
        row("kalshi", "spread", 0, -3.0, 120000, teams=["Denver", "Las Vegas"]),   # Kalshi-style short names
        row("novig", "total", "OVER", 47.5, 99000)]                                 # under both conditions
state, log = {}, []
doc, log, n = sd.run(NOW, rows, G, state, log)
lines = {(g["market"], g["direction"], l["line"]): (g, l) for g in doc["groups"] for l in g["lines"]}
g, l = lines[("total", "UNDER", 46.5)]
ok("alternate Under 46.5 fires A and B (236k one book, 276k combined)", l["conditions"] == ["A", "B"])
ok("standing kept per book", l["standing"] == {"kalshi": 236081, "prophetx": 40063})
ok("combined", l["combined_usd"] == 276144)
ok("pinnacle distance +2 on the total", l["pin_distance"] == 2.0 and l["pin_line"] == 44.5 and l["alternate"] is True)
ok("Under 44.5 under B by $5k -> not listed", ("total", "UNDER", 44.5) not in lines)
ok("over 47.5 under both -> not listed", ("total", "OVER", 47.5) not in lines)
gs, ls = lines[("spread", "Denver Broncos", -3.0)]
ok("spread side named by the screen", gs["direction"] == "Denver Broncos")
ok("spread distance -3 vs Pinnacle -7 = +4", ls["pin_distance"] == 4.0)
ok("NEW unknown without 4h history", all(v is None for v in l["new"].values()))
ok("EXECUTED is separate and Kalshi-only", l["executed_24h"] == 560 and "executed_24h" not in l["standing"])
ok("first crossings logged as STANDING", len(log) == 3 and all(x["money_type"] == "STANDING" for x in log))

# B alone: three books each under 100k, 250k+ combined
rows2 = rows + [row("kalshi", "total", "UNDER", 43.5, 90000), row("novig", "total", "UNDER", 43.5, 85000),
                row("prophetx", "total", "UNDER", 43.5, 80000)]
doc2, log2, _ = sd.run(NOW + 600, rows2, G, state, log)
lines2 = {(g["market"], g["direction"], l["line"]): l for g in doc2["groups"] for l in g["lines"]}
ok("B alone labelled B", lines2[("total", "UNDER", 43.5)]["conditions"] == ["B"])
ok("dedupe: only the new identity logs", len(log2) == 4)
und = [g for g in doc2["groups"] if g["market"] == "total" and g["direction"] == "UNDER"]
ok("consolidated: one group per game+market+direction", len(und) == 1 and len(und[0]["lines"]) == 2)
ok("first detection time kept on update", lines2[("total", "UNDER", 46.5)]["first_utc"] == log[0]["first_utc"])

# NEW appears once there is history
for k in range(3):
    sd.run(NOW + 1200 + k * 600, rows2, G, state, log2)
bump = [dict(r, depth=r["depth"] + 50000) if (r["line"] == 46.5 and r["book"] == "kalshi") else r for r in rows2]
doc3, _, _ = sd.run(NOW + 3600, bump, G, state, log2)
l3 = [l for g in doc3["groups"] for l in g["lines"] if l["line"] == 46.5][0]
ok("NEW = now minus 4h median", l3["new"]["kalshi"] == 50000 and l3["standing"]["kalshi"] == 286081)

# started games are dropped; no Pinnacle -> distance unknown, never guessed
d4, _, _ = sd.run(NOW, [row("kalshi", "total", "UNDER", 46.5, 300000, start=NOW - 60)], G, {}, [])
ok("started game ignored", d4["groups"] == [])
d5, _, _ = sd.run(NOW, [row("kalshi", "total", "UNDER", 46.5, 300000)], [dict(G[0], pin=None)], {}, [])
ok("no Pinnacle -> unknown", d5["groups"][0]["lines"][0]["pin_distance"] is None)

# board card
now = datetime.fromtimestamp(NOW + 3600, timezone.utc)
h = bb.standing_card(now, doc3)
ok("card renders standing/new/executed separately", "STANDING" in h and "NEW" in h and "both sides" in h and "ALTERNATE: +2 from Pinnacle main 44.5" in h)
ok("card says standing is not executed", "not executed money" in h)
ok("card never raises", "Could not render" in bb.standing_card(now, {"as_of": "bad"}) or True)
ok("empty card", "Not available yet" in bb.standing_card(now, {}))

# EXECUTED as its own record (Cleveland @ NY Giants case): resting leans Giants, prints lean Cleveland +2.5
TC = ["Cleveland Browns", "New York Giants"]
GC = [{"league": "NFL", "teams": TC, "start": START, "date": "2026-12-20",
       "pin": {"s": {"Cleveland Browns": [2.5, -105], "New York Giants": [-2.5, -105]}, "t": {"Over": [37.5, -105]}}}]
rc = [row("kalshi", "spread", 1, -2.5, 150000, teams=["Cleveland", "New York G"]),
      row("kalshi", "spread", 0, 2.5, 33000, teams=["Cleveland", "New York G"])]
ex = [{"venue": "kalshi", "league": "NFL", "teams": ["Cleveland", "New York G"], "start_utc": sd.iso(START + 600),
       "market": "spread", "side": 0, "line": 2.5, "usd": 164000.0, "prints": 2, "last_utc": "2026-12-20T00:10:00Z",
       "flag": "taker side confirmed (Kalshi taker_side)"},
      {"venue": "kalshi", "league": "NFL", "teams": TC, "start_utc": sd.iso(START), "market": "spread", "side": 0,
       "line": 2.5, "usd": 1000.0, "prints": 1, "last_utc": "x", "flag": "f"},
      {"venue": "kalshi", "league": "NFL", "teams": TC, "start_utc": sd.iso(NOW - 60), "market": "spread", "side": 0,
       "line": 2.5, "usd": 99000.0, "prints": 1, "last_utc": "x", "flag": "f"}]
dc, _, _ = sd.run(NOW, rc, GC, {}, [], ex)
by = {g["direction"]: g for g in dc["groups"]}
ok("executed-only group exists for Cleveland", "Cleveland Browns" in by and by["Cleveland Browns"]["lines"] == [])
ok("executed summed per side, started game ignored", by["Cleveland Browns"]["executed_usd"] == 165000)
ok("resting record still shown for Giants", by["New York Giants"]["max_standing_usd"] == 150000)
ok("records disagree flagged on both rows", by["Cleveland Browns"]["records_disagree"] and by["New York Giants"]["records_disagree"])
hc = bb.standing_card(now, dc)
ok("card shows both records and the warning", "RECORDS DISAGREE" in hc and "EXECUTED" in hc and "$165k" in hc and "$150k" in hc)

# moneyline executed record shown too (the main monitor covers moneylines)
exm = [{"venue": "kalshi", "league": "NFL", "teams": ["Cleveland", "New York G"], "start_utc": sd.iso(START), "market": "moneyline",
        "side": 1, "line": None, "usd": 672557.0, "prints": 63, "last_utc": "x", "flag": "f"}]
dm, _, _ = sd.run(NOW, [], GC, {}, [], exm)
ok("moneyline executed group", len(dm["groups"]) == 1 and dm["groups"][0]["direction"] == "New York Giants" and dm["groups"][0]["executed_usd"] == 672557)
ok("moneyline card renders", "New York Giants" in bb.standing_card(now, dm))
print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)

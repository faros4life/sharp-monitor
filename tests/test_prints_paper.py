"""Dec 20 (Muse's pre-registration, Peter's GO): executed prints vs resting depth - ladder, floor, fee, taker side,
first-print signal, 60-minute volume, depth agreement, grading, forward-only first poll. No network."""
import os
import sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import prints_paper as pp

P = F = 0


def ok(name, cond):
    global P, F
    if cond:
        P += 1
    else:
        F += 1
        print("FAIL", name)


# ladder and floor
ok("NFL $4,999 is below the floor", pp.rung(4999, "NFL") is None)
ok("NFL $5,000 -> 5-10k", pp.rung(5000, "NFL") == "5-10k")
ok("NBA $2,500 -> 2.5-5k (basketball floor)", pp.rung(2500, "NBA") == "2.5-5k")
ok("NCAAB $2,499 is below the floor", pp.rung(2499, "NCAAB") is None)
ok("NHL $2,500 is below the floor (not basketball)", pp.rung(2500, "NHL") is None)
ok("$27,000 -> 25-30k", pp.rung(27000, "NFL") == "25-30k")
ok("$42,000 -> 40-45k (5k steps past 30k)", pp.rung(42000, "NFL") == "40-45k")

# Kalshi fee: 0.07 x p x (1-p) per contract, rounded up to the cent
ok("fee at 0.50 = 0.02 (0.0175 rounded up)", pp.kalshi_fee(0.50) == 0.02)
ok("fee at 0.90 = 0.01 (0.0063 rounded up)", pp.kalshi_fee(0.90) == 0.01)
ok("after-fee 0.50 -> 0.52", pp.after_fee(0.50) == 0.52)
ok("american 0.52 -> -108", pp.american(0.52) == -108)

# side mapping (the monitor's own)
T = ["Jacksonville", "Houston"]
ok("YES on 'Houston wins by over 3.5' = Houston -3.5", pp.side_of("SPREAD", "Houston wins by over 3.5 points", T, "NFL", "yes", 3.5) == (1, -3.5))
ok("NO on it = Jacksonville +3.5", pp.side_of("SPREAD", "Houston wins by over 3.5 points", T, "NFL", "no", 3.5) == (0, 3.5))
ok("NO on 'Over 44.5' = UNDER 44.5", pp.side_of("TOTAL", "Over 44.5 points scored", T, "NFL", "no", 44.5) == ("UNDER", 44.5))

# signals from a tape
NOW = datetime(2026, 12, 20, 15, 0, tzinfo=timezone.utc).timestamp()
ST = NOW + 3 * 3600
iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
ev = {"title": "Jacksonville at Houston"}
mk = {"ticker": "KXNFLSPREAD-26DEC20JAXHOU-HOU3", "yes_sub_title": "Houston wins by over 3.5 points", "floor_strike": 3.5,
      "occurrence_datetime": iso(ST + 3 * 3600)}   # Kalshi lists the start + 3h (measured Dec 21)
tr = [{"trade_id": "a", "taker_side": "no", "count": 12000, "no_price_dollars": "0.49", "created_time": iso(NOW - 600)},    # $5,880 JAX +3.5
      {"trade_id": "b", "taker_side": "no", "count": 20000, "no_price_dollars": "0.50", "created_time": iso(NOW - 300)},    # later, same side
      {"trade_id": "c", "taker_side": "yes", "count": 5000, "yes_price_dollars": "0.51", "created_time": iso(NOW - 200)},   # HOU, $2,550 < floor
      {"trade_id": "d", "taker_side": "yes", "count": 99999, "yes_price_dollars": "0.51", "created_time": iso(ST - 1800)}]  # inside 60 min of start
sigs, seen = {}, {}
n, large = pp.process_trades(tr, "NFL", "SPREAD", ev, mk, sigs, NOW, seen)
ok("one signal: the first large print (Jaguars +3.5)", n == 1 and len(sigs) == 1)
s = next(iter(sigs.values()))
ok("... side JAX +3.5, taker confirmed", s["side"] == 0 and s["line"] == 3.5 and "confirmed" in s["taker_flag"])
ok("... notional $5,880, rung 5-10k", s["notional"] == 5880.0 and s["rung"] == "5-10k")
ok("... after-fee price 0.51 (0.49 + 0.02)", s["price_after_fee"] == 0.51)
ok("... later same-side print counts in the 60-minute volume", s["vol60"] == 10000.0)
ok("a print inside 60 minutes of start never signals", not any(v["side"] == 1 for v in sigs.values()))
ok("a repeat read of the same trades adds nothing", pp.process_trades(tr, "NFL", "SPREAD", ev, mk, sigs, NOW, seen) == (0, 0))

# depth agreement
s["trade_ts"] = NOW - 600
dep_same = [{"league": "NFL", "date": s["date"], "teams": ["Jacksonville Jaguars", "Houston Texans"], "market": "spread",
             "side": 0, "line": 3.5, "alerted_utc": iso(NOW - 3600), "start_utc": iso(ST)}]
dep_opp = [dict(dep_same[0], side=1, line=-3.5)]
ok("depth alert same side -> AGREE", pp.depth_state(s, dep_same) == "AGREE")
ok("depth alert other side -> CONFLICT", pp.depth_state(s, dep_opp) == "CONFLICT")
ok("both -> BOTH", pp.depth_state(s, dep_same + dep_opp) == "BOTH")
ok("none -> PRINTS ONLY", pp.depth_state(s, []) == "PRINTS ONLY")
late = [dict(dep_same[0], alerted_utc=iso(NOW - 600 + 3 * 3600))]
ok("a depth alert more than 60 min after the print does not count", pp.depth_state(s, late) == "PRINTS ONLY")
other_line = [dict(dep_opp[0], line=-7.5)]
ok("a different spread line on the other side is not a conflict", pp.depth_state(s, other_line) == "PRINTS ONLY")

# grading from Kalshi's market result
import liquidity_monitor as lm
s["start_utc"] = iso(NOW - 5 * 3600)
lm.get = lambda url, params=None, tries=3: {"market": {"result": "no"}}
ok("graded one", pp.grade(sigs, NOW) == 1)
ok("taker NO + result NO = W at 1/0.51 - 1", s["result"] == "W" and abs(s["units"] - (1 / 0.51 - 1)) < 1e-3)

# poll: first poll is forward-only (records volumes, no signals); a failed run is logged, never silent
import registry
store = {}
registry.read_json = lambda p, timeout=15: (store.get(p), None if p in store else "http 404")
registry.put_json = lambda p, obj, message="": (store.__setitem__(p, obj) or True)
lm.now_utc = lambda: datetime.fromtimestamp(NOW, timezone.utc)
pp.kalshi_markets = lambda now_s: [("NFL", "SPREAD", ev, dict(mk, volume=500000))]
pp.kalshi_trades = lambda t, m: tr
pp.depth_alerts = lambda: []
ok("first poll ok", pp.poll() == 0)
ok("... records no signal (forward only, no backfill)", store[pp.SIGNALS] == {})
ok("... sets a forward start date", store[pp.STATE]["forward_start"] == "2026-12-21")
pp.kalshi_markets = lambda now_s: [("NFL", "SPREAD", ev, dict(mk, volume=600000))]
ok("second poll reads the moved market", pp.poll() == 0 and len(store[pp.SIGNALS]) == 1)


def boom(now_s):
    raise RuntimeError("kalshi down")


pp.kalshi_markets = boom
ok("a failed poll returns 1", pp.main() == 1)
ok("... is logged to the failures log", store[pp.FAILURES][-1]["stage"] == "poll")
ok("... and leaves the window open for recovery", store[pp.STATE]["failed_since"] is not None)

print(f"{P} passed, {F} failed")
sys.exit(1 if F else 0)

#!/usr/bin/env python3
"""Dec 9 (Peter: "BOT IS FASTER", "Pinnacle fair or better", "Skip games I already hold", "BID IF NOT THERE"): a 12K
trigger with no spread print is priced at Pinnacle's no-vig fair and bet by the bot - zero tolerance, the lane's resting
bid at that number if nothing is there. Pure, synthetic rows."""
from datetime import datetime, timedelta, timezone
import os as _os_v2
_os_v2.environ["EXEC_12K_V2"] = "off"   # Dec 11: these tests pin the ORIGINAL 12K strategy (retired); v2 is tested in test_12k_v2.py
import executor as ex

NOW = datetime(2026, 12, 9, 20, 0, tzinfo=timezone.utc)
ISO = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")
OK, BAD = [], []


def ck(name, got, want):
    (OK if got == want else BAD).append(name)
    print(("  ok   " if got == want else "  FAIL ") + f"{name}: got {got!r} want {want!r}")


START = NOW + timedelta(hours=29)
TRIG = {"alerted_utc": ISO(NOW - timedelta(hours=14)), "league": "NFL", "market": "moneyline", "book": "kalshi",
        "game": "Minnesota vs New England", "side": "Minnesota", "side_label": "Minnesota", "teams": ["Minnesota", "New England"],
        "start_utc": ISO(START), "price_american": -223,
        "depth_by_book": {"Kalshi": {"this_side": 3000000}, "Novig": {"this_side": 60000}, "ProphetX": {"this_side": 40000}}}


def odds(age=3, pin=True, fair=(-4.5, -102), start=START, lg="NFL"):
    g = {"lg": lg, "away": "Minnesota Vikings", "home": "New England Patriots", "start": ISO(start),
         "books": {"novig": {"s": {"Minnesota Vikings": [-4.5, -102]}}}, "fair": {"s": {}}}
    if pin:
        g["books"]["pinnacle"] = {"s": {"Minnesota Vikings": [-4.5, -108], "New England Patriots": [4.5, -104]}}
    if fair:
        g["fair"]["s"]["Minnesota Vikings"] = list(fair)
    return {"updated_utc": ISO(NOW - timedelta(minutes=age)), "games": [g]}


ck("the trigger row qualifies as 12K (three books >= $12k on the ML print)", ex.k12_qualifies(TRIG), True)

print("1. no spread print + fresh Pinnacle fair -> the bot gets a play at fair")
sel, sk = ex.k12_select([TRIG], NOW, odds())
ck("one play selected", len(sel), 1)
x = sel[0] if sel else {}
ck("the play is the spread at Pinnacle's fair", (x.get("market"), x.get("line"), x.get("price_american"), x.get("book")),
   ("spread", -4.5, -102, "pinnacle"))
ck("it is flagged fair-priced and sourced", (x.get("k12_fair"), x.get("k12_spread_source")), (True, ex.K12_FAIR_SRC))
ck("the bet string the order path reads", ex.k12_bet(x), "Minnesota -4.5 (-102)")
ck("not a miss", ex.K12_MISSES, [])

print("2. never guessed - each of these stays a MISS (then the manual-play message)")
for name, od in (("odds screen 30 min stale", odds(age=30)), ("no Pinnacle spread on the game", odds(pin=False)),
                 ("no fair for the side", odds(fair=None)), ("game not on the screen", odds(start=START + timedelta(hours=30))),
                 ("odds screen unreadable", "garbage")):
    sel, sk = ex.k12_select([TRIG], NOW, od)
    ck(f"{name}: nothing bet", sel, [])
    ck(f"{name}: recorded as a miss with its reason", len(ex.K12_MISSES) == 1 and bool(ex.K12_MISSES[0].get("k12_fair_why")), True)
sel, sk = ex.k12_select([TRIG], NOW)
ck("without an odds screen (every older caller) the behavior is unchanged: a miss", (sel, len(ex.K12_MISSES)), ([], 1))

print("3. a real spread print still wins over fair (nothing changes for normal 12K plays)")
SPR = {"alerted_utc": ISO(NOW - timedelta(hours=13)), "league": "NFL", "market": "spread", "book": "novig",
       "game": "Minnesota vs New England", "side": "Minnesota", "side_label": "Minnesota", "teams": ["Minnesota", "New England"],
       "start_utc": ISO(START), "price_american": 101, "line": -4.0}
_real = ex.k12_spread_play
ex.k12_spread_play = lambda rows, trig: (dict(SPR), "direct")   # a print exists (matching itself is test_12k_lane's job)
try:
    sel, _ = ex.k12_select([TRIG, SPR], NOW, odds())
finally:
    ex.k12_spread_play = _real
ck("the printed spread is played, not fair", (len(sel), sel[0].get("k12_fair"), sel[0].get("line")) if sel else None, (1, None, -4.0))

print("4. zero tolerance for a fair-priced play; every other lane unchanged")
ck("fair-priced 12K: 0 cents on Novig and ProphetX", (ex.take_tol_cents({"k12_fair": True, "source": "12k"}, "novig"),
                                                     ex.take_tol_cents({"k12_fair": True, "source": "12k"}, "prophetx")), (0, 0))
ck("normal 12K: 2 cents on Novig / ProphetX, 0 on Kalshi", (ex.take_tol_cents({"source": "12k"}, "novig"),
                                                          ex.take_tol_cents({"source": "12k"}, "kalshi")), (2, 0))
ck("DOGS keeps 2 cents on every book", ex.take_tol_cents({"source": "dogs"}, "kalshi"), ex.DOGS_TOL_CENTS)
src = open("executor.py").read()
ck("evaluate() zeroes the allowance and records it for the order-time recheck",
   "if fair0:" in src and "px_tol = 0.0" in src and '"fair0": fair0' in src and 'if rv.get("fair0")' in src, True)

print("5. it flows into the lane as a normal 12K play")
import json, os, tempfile
d = tempfile.mkdtemp()
feed, scr = os.path.join(d, "a.json"), os.path.join(d, "o.json")
json.dump({"alerts": [TRIG]}, open(feed, "w"))
json.dump(odds(), open(scr, "w"))
old = (ex.DOGS_FEED, ex.ODDS_SCREEN)
ex.DOGS_FEED, ex.ODDS_SCREEN = feed, scr
try:
    plays = ex.k12_plays(NOW)
finally:
    ex.DOGS_FEED, ex.ODDS_SCREEN = old
p = plays[0] if plays else {}
ck("a 12K play dict comes out", (len(plays), p.get("source"), p.get("k12_fair")), (1, "12k", True))
ck("its gate price is fair, routed best-price (Pinnacle is not a venue)",
   ((p.get("k12_entry") or {}).get("price_after_fee"), (p.get("k12_entry") or {}).get("book_key")), (-102, "pinnacle"))
ck("unit unchanged: $200 to win", ex.K12_UNIT, 200.0)
ck("the reason says how it was priced", "Pinnacle's no-vig fair" in (p.get("rules") or {}).get("reason", ""), True)

print(f"\nPASS {len(OK)}   FAIL {len(BAD)}")
raise SystemExit(1 if BAD else 0)

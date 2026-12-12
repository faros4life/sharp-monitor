#!/usr/bin/env python3
"""12K v2 (Peter, FINAL APPROVAL Dec 11 2026 4:26 PM). Pure, synthetic rows - no venue, no registry write.
Tiers $100/$200/$300 to win (flat $100 fallback), Pinnacle main spread only, 50/50 take / rest legs, take at most 10c
under fair, 6 games and $1,000 a day, $1,000 cumulative-loss pause (fail closed), original 12K off."""
import os
from datetime import datetime, timedelta, timezone

for k in ("EXEC_12K_V2", "EXEC_12K_V2_FLAT", "EXEC_12K_V2_REST_ONLY", "EXEC_12K_PAUSED", "EXEC_12K_DAILY_RISK", "EXEC_12K_MAX_PLAYS",
          "EXEC_12K_MIN_MONEY", "EXEC_12K_V2_TAKE_TOL"):
    os.environ.pop(k, None)
os.environ["EXEC_12K_DAILY_RISK"], os.environ["EXEC_12K_MAX_PLAYS"] = "1200", "5"   # the old workflow values: void in v2
import executor as ex

NOW = datetime(2026, 12, 12, 20, 0, tzinfo=timezone.utc)
ISO = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")
OK, BAD = [], []


def ck(name, got, want):
    (OK if got == want else BAD).append(name)
    print(("  ok   " if got == want else "  FAIL ") + f"{name}: got {got!r} want {want!r}")


START = NOW + timedelta(hours=29)


def trig(k, n, p, side="Minnesota", hrs=14):
    return {"alerted_utc": ISO(NOW - timedelta(hours=hrs)), "league": "NFL", "market": "moneyline", "book": "kalshi",
            "game": "Minnesota vs New England", "side": side, "side_label": side, "teams": ["Minnesota", "New England"],
            "start_utc": ISO(START), "price_american": -223,
            "depth_by_book": {"Kalshi": {"this_side": k}, "Novig": {"this_side": n}, "ProphetX": {"this_side": p}}}


def odds(fair=(-4.5, -102)):
    g = {"lg": "NFL", "away": "Minnesota Vikings", "home": "New England Patriots", "start": ISO(START),
         "books": {"pinnacle": {"s": {"Minnesota Vikings": [-4.5, -108], "New England Patriots": [4.5, -104]}}},
         "fair": {"s": {"Minnesota Vikings": list(fair)}}}
    return {"updated_utc": ISO(NOW - timedelta(minutes=3)), "games": [g]}


print("0. switches and caps")
ck("v2 is the strategy", ex.K12_V2, True)
ck("the lane is PAUSED in code until activation", (ex.K12_PAUSED, ex.K12_LIVE), (True, False))
ck("Peter's v2 caps replace the old env values ($1,000 / 6 games; $25k floor)",
   (ex.K12_DAILY_RISK, ex.K12_MAX_PLAYS, ex.K12_MIN_MONEY), (1000.0, 6, 25000.0))
ck("take tolerance 10c", ex.K12_V2_TAKE_TOL_CENTS, 10)
ck("loss stop $1,000", ex.K12_V2_LOSS_STOP, 1000.0)

print("1. tiers - the highest bar cleared on EVERY book (flat $100 after gate 1 failed; tiers still recorded)")
ck("FLAT is the default after the gate result", ex.K12_V2_FLAT, True)
ck("T3 top quarter on all three - recorded as T3, sized flat", ex.k12_tier(trig(5e6, 230e3, 90e3)), (3, 100.0))
ck("T2 median on all three - recorded as T2, sized flat", ex.k12_tier(trig(3.3e6, 124e3, 46e3)), (2, 100.0))
ck("the approved tier sizes are kept for a re-test", [u for _, _, u in ex.K12_V2_TIERS], [300.0, 200.0, 100.0])
ck("T2 bar missed on ONE book -> T1", ex.k12_tier(trig(5e6, 230e3, 45e3)), (1, 100.0))
ck("T1 $25k on Novig and ProphetX", ex.k12_tier(trig(30e3, 25e3, 25e3)), (1, 100.0))
ck("under $25k on one book -> no tier", ex.k12_tier(trig(5e6, 24999, 90e3)), (None, None))
ck("the old $12k print no longer qualifies", ex.k12_qualifies(trig(3e6, 60e3, 20e3)), False)

print("2. selection - Pinnacle main spread only, tier and unit carried")
sel, sk = ex.k12_select([trig(5e6, 230e3, 90e3)], NOW, odds())
x = sel[0] if sel else {}
ck("one play", len(sel), 1)
ck("Pinnacle's main spread at fair", (x.get("market"), x.get("line"), x.get("price_american"), x.get("book")),
   ("spread", -4.5, -102, "pinnacle"))
ck("v2 tier 3 recorded, to win $100 (flat)", (x.get("k12_v2"), x.get("k12_tier"), x.get("k12_unit")), (True, 3, 100.0))
SPR = {"alerted_utc": ISO(NOW - timedelta(hours=13)), "league": "NFL", "market": "spread", "book": "novig",
       "game": "Minnesota vs New England", "side": "Minnesota", "teams": ["Minnesota", "New England"], "line": -3.5,
       "start_utc": ISO(START), "price_american": -110}
sel, sk = ex.k12_select([trig(5e6, 230e3, 90e3), SPR], NOW, odds())
ck("a spread print is ignored (the retired path): still Pinnacle's -4.5", [s.get("line") for s in sel], [-4.5])
sel, sk = ex.k12_select([trig(5e6, 230e3, 90e3)], NOW, None)
ck("no odds screen -> no play, recorded as a miss", (sel, len(ex.K12_MISSES)), ([], 1))
sel, sk = ex.k12_select([trig(5e6, 230e3, 90e3, side="Minnesota"), trig(5e6, 230e3, 90e3, side="New England", hrs=13)],
                        NOW, odds())
ck("first print only, first side stays", [s.get("side") for s in sel], ["Minnesota"])

print("3. the play dict and the legs")
p = {"source": "12k", "k12_v2": True, "k12_tier": 3, "k12_unit": 300.0, "k12_fair": True}
ck("TAKE leg tolerance: 10c under fair (not the 0c of the retired fair path)", ex.take_tol_cents(p, "novig"), 10)
ck("retired fair path keeps 0c", ex.take_tol_cents({"source": "12k", "k12_fair": True}, "novig"), 0)
r_take, w_take = ex.live_stake(-104, 150.0)
r_rest, w_rest = ex.live_stake(-102, 150.0)
ck("take half of T3 at -104 wins $150", round(w_take, 2), 150.0)
ck("rest half of T3 at fair -102 wins $150", round(w_rest, 2), 150.0)
ck("whole position under the $1,000 day cap", r_take + r_rest < 1000.0, True)
lv = {"go": True, "k12_v2": True, "unit": 300.0, "rest_risk": r_rest, "risk": r_take,
      "order": {"status": "placed", "fills_read": True, "filled_stake": r_take}}
ex.px_live.LIVE, _rb = True, ex.REST_BOOKS
try:
    ex.REST_BOOKS = ex.REST_BOOKS or ["novig"]
    ck("REST half rests even when the TAKE half filled fully", ex.rest_wanted({"live": lv}), True)
    lv_err = dict(lv, order={"status": "error"})
    ck("no rest after a take that errored (unknown exposure)", ex.rest_wanted({"live": lv_err}), False)
finally:
    ex.REST_BOOKS = _rb
SRC = open(ex.__file__).read()
ck("rest_bid budgets the WHOLE position for a v2 play", 'float(_lv_in.get("unit")) if _lv_in.get("k12_v2")' in SRC, True)
ck("the daily cap is charged take + rest up front", '_gate_r = (lr + _v2x["rest_risk"]) if _v2 else lr' in SRC, True)

print("4. the $1,000 cumulative-loss pause - fail closed")
def loss(doc, now=NOW):
    ex.K12V2_PNL.clear()
    ex.K12V2_PNL["doc"] = doc
    return ex.k12v2_loss_ok(now)[0]
fresh = ISO(NOW - timedelta(minutes=30))
ck("no ledger file -> refuse", loss({"_error": "http 404"}), False)
ck("stale ledger (4h) -> refuse", loss({"pnl": 0.0, "updated_utc": ISO(NOW - timedelta(hours=4))}), False)
ck("down $999.99 -> trades", loss({"pnl": -999.99, "updated_utc": fresh}), True)
ck("down $1,000 -> PAUSED", loss({"pnl": -1000.0, "updated_utc": fresh}), False)
ck("up money -> trades", loss({"pnl": 412.5, "updated_utc": fresh}), True)
ex.K12V2_PNL.clear()

print("5. rest only (Peter, Dec 12 5:46 AM: drop the take leg) - ON by default; the lane itself stays PAUSED")
ck("rest-only is ON by default (Peter, Dec 12)", ex.K12_V2_REST_ONLY, True)
ck("...and the lane is still PAUSED by default", ex.K12_PAUSED and not ex.K12_LIVE, True)
ck("rest-only sizes the resting bid on the FULL unit", '_rest_r = live_stake(int(_fair_am), _U if _rest_only else _U / 2.0)[0]' in SRC, True)
ck("rest-only charges the day cap the full resting risk", 'g_ok, g_why = k12_gate(_v2x["rest_risk"], lk)' in SRC, True)
ck("rest-only never reaches the take block", 'if _rest_only:\n                    pass   # r["live"] already decided' in SRC, True)
ex.px_live.LIVE, _rb = True, ex.REST_BOOKS
try:
    ex.REST_BOOKS = ex.REST_BOOKS or ["novig"]
    lvr = {"go": False, "lane": "12k", "k12_rest_only": True, "k12_v2": True, "unit": 100.0, "rest_risk": 102.0,
           "why": ["12K v2 REST ONLY: no take - resting bid at Pinnacle fair, full unit"]}
    ck("rest-only play rests when a take price existed", ex.rest_wanted({"live": lvr, "books": {}, "verdict": "WOULD PLACE"}), True)
    ck("rest-only play rests when no book had the price",
       ex.rest_wanted({"live": lvr, "books": {}, "verdict": "SKIP", "reason": "price: no book"}), True)
    ck("a refused rest-only play (cap) never rests",
       ex.rest_wanted({"live": {"go": False, "lane": "12k", "why": ["12K daily risk cap"]}, "books": {},
                       "verdict": "WOULD PLACE"}), False)
    ck("rest-only play with any other skip reason does not rest",
       ex.rest_wanted({"live": lvr, "books": {}, "verdict": "SKIP", "reason": "conflict"}), False)
finally:
    ex.REST_BOOKS = _rb
import subprocess
on = subprocess.run(["python3", "-c", "import executor as ex; print(ex.K12_V2_REST_ONLY, ex.K12_PAUSED)"],
                    env=dict(os.environ, EXEC_12K_V2_REST_ONLY="on"), capture_output=True, text=True).stdout.split()
ck("EXEC_12K_V2_REST_ONLY=on turns it on, and the lane stays PAUSED", on[-2:], ["True", "True"])
off = subprocess.run(["python3", "-c", "import executor as ex; print(ex.K12_V2_REST_ONLY)"],
                     env=dict(os.environ, EXEC_12K_V2_REST_ONLY="off"), capture_output=True, text=True).stdout.split()
ck("EXEC_12K_V2_REST_ONLY=off restores the 50/50 take+rest", off[-1:], ["False"])

print(f"\n{len(OK)} passed, {len(BAD)} failed")
raise SystemExit(1 if BAD else 0)

"""Dec 10 (Peter: "GO", item 3 - fills). A BM1 Novig take is sent with its limit AT the Hard Rock alert price (BM1's
floor), not the best price on screen: Novig fills the best resting prices first, so a one-level move in the 40-70 s
before the order lands no longer loses the play (Vikings @ Patriots Over 39.5, REJECTED at -104 with depth to -110).
Contract count unchanged. OFFLINE - novig_place is stubbed and raises before anything could be sent."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from datetime import datetime, timedelta, timezone
import executor as ex

OK, BAD = [], []


def ok(name, cond, got=""):
    (OK if cond else BAD).append(name)
    print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"   got: {got}"))


ok("-110 alert -> 0.523 (rounded DOWN, never worse than the alert)",
   ex.bm1_floor_cost({"play": {"bm1_alert_dec": ex._am_dec(-110)}}) == 0.523,
   ex.bm1_floor_cost({"play": {"bm1_alert_dec": ex._am_dec(-110)}}))
ok("-303 alert -> 0.751", ex.bm1_floor_cost({"play": {"bm1_alert_dec": ex._am_dec(-303)}}) == 0.751,
   ex.bm1_floor_cost({"play": {"bm1_alert_dec": ex._am_dec(-303)}}))
ok("+170 alert -> 0.370", ex.bm1_floor_cost({"play": {"bm1_alert_dec": ex._am_dec(170)}}) == 0.370,
   ex.bm1_floor_cost({"play": {"bm1_alert_dec": ex._am_dec(170)}}))
ok("no alert price -> None (the plan's own limit stands)", ex.bm1_floor_cost({"play": {}}) is None)
ok("unreadable alert -> None", ex.bm1_floor_cost({"play": {"bm1_alert_dec": "x"}}) is None)


class Sent(Exception):
    pass


CAP = {}


def fake_place(outcome_id, limit_cost, qty, label="", ttl_ms=None, key=""):
    CAP.update(limit_cost=limit_cost, qty=qty, ttl_ms=ttl_ms)
    raise Sent()


saved = {k: getattr(ex, k) for k in ("_unit_ledger_mode", "notify_once", "tg", "push")}
saved_place, saved_plan = ex.book_live.novig_place, ex.book_live.plan
ex._unit_ledger_mode = lambda: "off"
ex.notify_once = lambda *a, **k: False
ex.tg = lambda *a, **k: True
ex.push = lambda *a, **k: True
ex.book_live.novig_place = fake_place


def run(lane, alert_dec, plan=(0.51, 203), fair_dec=1.9346, source=None, levels=({"price": 0.505}, {"price": 0.51})):
    CAP.clear()
    ex.book_live.plan = lambda *a, **k: plan
    p = {"sport": "NFL", "game": "Minnesota Vikings @ New England Patriots", "bet": "Over 39.5 (-110)",
         "source": source or lane,
         # Dec 11: was the fixed "2026-12-11T01:15:00Z" - once that time passed, the GTT window was negative and the
         # rest case failed on the clock, not on the rule. A start a day ahead tests the same rule on any date.
         "start_utc": (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"), "bm1_alert_dec": alert_dec,
         "bm1_fair_dec": fair_dec}
    r = {"play": p, "entry": {"price_after_fee": -110},
         "live": {"lane": lane, "book": "novig", "ids": {"outcome_id": "o1"}, "px": {"buy": list(levels), "thr": -112},
                  "risk": 103.6, "line": 39.5}}
    try:
        ex.live_order_other(r)
    except Sent:
        pass
    return CAP.copy(), r


try:
    got, r = run("bm1", ex._am_dec(-110))
    # Dec 13: the floor is snapped DOWN to Novig's price grid (0.523 was rejected: INVALID_PRICE, never reached the book)
    ok("BM1: the limit goes out at the -110 floor snapped to the grid (0.52), not -104 (0.51)", got.get("limit_cost") == 0.52, got)
    got2, _ = run("bm1", ex._am_dec(-110), levels=())
    ok("BM1: no book levels to read -> whole-cent grid, still 0.52", got2.get("limit_cost") == 0.52, got2)
    ok("BM1: the limit is never worse than the alert (0.5238) and sits on the grid",
       got.get("limit_cost") <= 1 / ex._am_dec(-110) and abs(got.get("limit_cost") / 0.005 - round(got.get("limit_cost") / 0.005)) < 1e-6, got)
    ok("BM1: contract count unchanged (sized at the best price)", got.get("qty") == 203 * 100, got)
    ok("BM1: the best price is kept on the play for the record", r["live"].get("bm1_best_cost") == 0.51, r["live"])
    ok("BM1: floor -110 is worse than fair -107 -> fill-or-kill (a resting part never sits below fair)",
       got.get("ttl_ms") is None, got)
    got, r = run("bm1", ex._am_dec(-104), plan=(0.50, 207), fair_dec=ex._am_dec(-107))
    ok("BM1: best -100, alert -104 at/above fair -107 -> limit at the -104 floor snapped to the grid (0.505), rests GTT",
       got.get("limit_cost") == 0.505 and bool(got.get("ttl_ms")), got)
    got, r = run("bm1", ex._am_dec(-100), plan=(0.52, 199))
    ok("BM1: the plan's limit already worse than the floor (tolerance zone) -> left as planned",
       got.get("limit_cost") == 0.52, got)
    got, r = run("rules", ex._am_dec(-110), source="rules")
    ok("Lane 1: unchanged - the plan's best-price limit", got.get("limit_cost") == 0.51, got)
    got, r = run("board", ex._am_dec(-110), source="board")
    ok("Board V4: unchanged", got.get("limit_cost") == 0.51, got)
finally:
    for k, v in saved.items():
        setattr(ex, k, v)
    ex.book_live.novig_place, ex.book_live.plan = saved_place, saved_plan

print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)

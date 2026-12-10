"""Dec 10 (Peter: "Fix it" / "You can fill partial and rest the bid"). Vikings @ Patriots Over 39.5: the BM1 take went to
Novig as fill-or-kill at -104, came back REJECTED (less than the full size there 40 s after the read) and nothing filled
or rested. A BM1 take on Novig now goes GTT: it fills what is there and rests the remainder at the same price for a BM1
bid's window until 5 minutes before the start (Peter, 3:53 AM: "Why only 10 minutes. Should stay"); if Novig ends it
early and unfilled, the BM1 re-post rounds follow at Pinnacle's current fair.
OFFLINE - no network, no orders."""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import executor as ex

OK, BAD = [], []


def ok(name, cond, got=""):
    (OK if cond else BAD).append(name)
    print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"   got: {got}"))


SRC = open("executor.py", encoding="utf-8").read()
NOW = datetime(2026, 12, 10, 2, 54, tzinfo=timezone.utc)
START = NOW + timedelta(hours=22)
P = {"source": "bm1", "start_utc": START.strftime("%Y-%m-%dT%H:%M:%SZ"), "bm1_fair_dec": 1.9346}   # fair -107
C104 = 0.51            # -104 on Novig (no pre-game fee)
C110 = 0.524           # about -110: between the -110 alert floor and fair

# ---------------------------------------------------------------- 1 when a take goes GTT
ok("BM1 take at -104 (better than fair -107), 22 h out -> rests until 5 min before the start (not 10 min)",
   ex.bm1_take_ttl_ms(P, C104, NOW) == (22 * 60 - 5) * 60 * 1000, ex.bm1_take_ttl_ms(P, C104, NOW))
far = dict(P, start_utc=(NOW + timedelta(hours=30)).strftime("%Y-%m-%dT%H:%M:%SZ"))
ok("30 h out -> capped at the runner's 24 h GTT limit", ex.bm1_take_ttl_ms(far, C104, NOW) == 24 * 3600 * 1000,
   ex.bm1_take_ttl_ms(far, C104, NOW))
ok("a take priced below fair stays fill-or-kill (a resting part never sits below fair)",
   ex.bm1_take_ttl_ms(P, C110, NOW) is None, ex.bm1_take_ttl_ms(P, C110, NOW))
near = dict(P, start_utc=(NOW + timedelta(minutes=12)).strftime("%Y-%m-%dT%H:%M:%SZ"))
ok("12 min to the start -> the window ends 5 min before it (7 min)",
   ex.bm1_take_ttl_ms(near, C104, NOW) == 7 * 60 * 1000, ex.bm1_take_ttl_ms(near, C104, NOW))
late = dict(P, start_utc=(NOW + timedelta(minutes=9)).strftime("%Y-%m-%dT%H:%M:%SZ"))
ok("9 min to the start -> under Novig's 5-minute GTT minimum -> fill-or-kill",
   ex.bm1_take_ttl_ms(late, C104, NOW) is None)
ok("bm1_take_ttl_ms answers for BM1 only (other lanes: novig_take_ttl_ms, test_novig_take_gtt.py)",
   all(ex.bm1_take_ttl_ms(dict(P, source=s), C104, NOW) is None for s in ("rules", "board", "k12", "dogs", "r1")))
ok("novig_take_ttl_ms routes a BM1 play to the BM1 rule",
   ex.novig_take_ttl_ms({"play": P, "live": {"lane": "bm1"}}, C104, NOW) == ex.bm1_take_ttl_ms(P, C104, NOW))
ok("a re-post round is a bid already (rest_bid), never this path", ex.bm1_take_ttl_ms(dict(P, bm1_round=1), C104, NOW) is None)
ok("no fair on the play -> fill-or-kill (never guessed)", ex.bm1_take_ttl_ms(dict(P, bm1_fair_dec=None), C104, NOW) is None)
ok("no start -> fill-or-kill", ex.bm1_take_ttl_ms(dict(P, start_utc=None), C104, NOW) is None)
ok("unreadable limit -> fill-or-kill", ex.bm1_take_ttl_ms(P, "x", NOW) is None and ex.bm1_take_ttl_ms(P, 0, NOW) is None)
ok("the Novig take passes the GTT life to novig_place",
   "_gtt = novig_take_ttl_ms(r, limit_cost)" in SRC
   and 'novig_place(ids["outcome_id"], limit_cost, count * 100, label, _gtt, derive_key(p) or "")' in SRC)
ok("the sent note says what happens (fills now, the rest rests to 5 min before the start)",
   "the rest RESTS at this price until" in SRC and "(5 min before the start; Peter, Dec 10)" in SRC)

# ---------------------------------------------------------------- 2 the re-post rounds follow a GTT take
FLAG = {"utc": "2026-12-10T02:53:24Z", "league": "NFL", "game": "Minnesota Vikings @ New England Patriots",
        "event_id": "e1", "start_utc": P["start_utc"], "market": "total", "side": "OVER", "line": 39.5,
        "bet": "Over 39.5 (-110)", "hr_dec": 1.9091, "hr_price": -110, "fair_dec": 1.9346, "fair_price": -107,
        "status": "to_bot"}
KEY = ex.derive_key({"sport": "NFL", "game": FLAG["game"], "bet": ex.bm1_bet(FLAG)})
ok("flag key", KEY == "NFL|Minnesota Vikings @ New England Patriots|total|OVER", KEY)


def take_rows(resting=True, oid="T1"):
    j = {"status": "placed", "order_id": oid, "book": "novig", "asked_stake": 103.53, "filled_stake": None,
         "limit": -104, "resting": resting, "expires_utc": "2026-12-10T03:05:00Z"}
    led = {"status": "placed", "order_id": oid, "book": "novig", "asked_stake": 103.53, "filled_stake": None,
           "limit": -104}    # the run's ledger row: trimmed, no resting flag
    return [{"key": "bm1|" + KEY, "source": "bm1", "journal": True, "live_order": j, "start_utc": FLAG["start_utc"]},
            {"key": KEY, "source": "bm1", "live_order": led, "live_rest": None, "start_utc": FLAG["start_utc"]}]


def vrow(cid="T1", status="CANCELED", fq=0):
    return {"client_id": cid, "order_id": "V" + cid, "status": status, "filled_qty": fq, "qty": 20300,
            "price": "0.510", "fill_read": True, "ledger_leg": "live_order_other|" + KEY + "|39.5|-104",
            "play_key": KEY, "placed_utc": "2026-12-10T02:55:08Z"}


FAIR = lambda x: (-106, 1.9434)
T = NOW + timedelta(minutes=12)
saved = (ex.BM1_LIVE, ex.px_live.LIVE, ex.REST_BOOKS, ex._unit_ledger_mode)
ex.BM1_LIVE, ex.px_live.LIVE, ex.REST_BOOKS = True, True, ("novig", "kalshi")
ex._unit_ledger_mode = lambda: "off"
try:
    got = ex.bm1_reposts(T, rows=take_rows(), flags=[FLAG], venue=({"T1": vrow()}, {}), fair=FAIR)
    ok("a GTT take that ended unfilled gets round 1 at current fair", len(got) == 1 and got[0].get("bm1_round") == 1, got)
    ok("round 1 bids at fair now (-106), better than the -110 alert", bool(got) and got[0].get("bet") == "Over 39.5 (-106)",
       got and got[0].get("bet"))
    got = ex.bm1_reposts(T, rows=take_rows(), flags=[FLAG], venue=({"T1": vrow(status="CANCELED", fq=5000)}, {}), fair=FAIR)
    ok("a GTT take that PARTLY filled -> no more rounds (any fill ends them, Dec 6 rule)", got == [], got)
    got = ex.bm1_reposts(T, rows=take_rows(), flags=[FLAG], venue=({"T1": vrow(status="OPEN")}, {}), fair=FAIR)
    ok("a GTT take still resting -> waits (no second bid on top)", got == [], got)
    got = ex.bm1_reposts(T, rows=take_rows(resting=False), flags=[FLAG], venue=({"T1": vrow(status="REJECTED")}, {}),
                         fair=FAIR)
    ok("a fill-or-kill take (as before) never gets rounds - unchanged", got == [], got)
finally:
    ex.BM1_LIVE, ex.px_live.LIVE, ex.REST_BOOKS, ex._unit_ledger_mode = saved

print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)

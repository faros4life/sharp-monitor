"""Dec 10 (Peter: "Yes fix"): Lane 1, Board V4 and 12K takes on Novig fill what is there and rest the remainder at the
same price until 30 min before the start - the Oct 28 rest rule, which never ran for Novig (results come back a run
later from the home PC). Oct 28 - Dec 10: 55 Novig fill-or-kill takes filled, 5 came back REJECTED and were lost whole.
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


NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


def r(lane=None, source="rules", hours=22.0, alert=-110):
    lv = {"go": True}
    if lane:
        lv["lane"] = lane
    return {"play": {"source": source, "start_utc": (NOW + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")},
            "live": lv, "entry": {"price_after_fee": alert}}


C_AT = 1 / ex._am_dec(-110)        # exactly the -110 alert number
C_BETTER = 1 / ex._am_dec(-104)    # better than the alert
C_TOL = C_AT + 0.02                # 2c worse: the tolerance band
FULL = int((22 * 60 - 30) * 60 * 1000)

ok("Lane 1 (unlabelled play) at the alert number, 22 h out -> rests until 30 min before the start",
   ex.novig_take_ttl_ms(r(), C_AT, NOW) == FULL, ex.novig_take_ttl_ms(r(), C_AT, NOW))
ok("Lane 1 better than the alert -> same", ex.novig_take_ttl_ms(r(), C_BETTER, NOW) == FULL)
ok("Board V4 -> same", ex.novig_take_ttl_ms(r(lane="board", source="board"), C_AT, NOW) == FULL)
ok("12K -> same", ex.novig_take_ttl_ms(r(lane="12k", source="12k"), C_AT, NOW) == FULL)
ok("a take inside the 2c tolerance stays fill-or-kill (a resting bid never sits at the tolerance)",
   ex.novig_take_ttl_ms(r(), C_TOL, NOW) is None)
ok("45 min out -> rests 15 min (to 30 min before the start)",
   ex.novig_take_ttl_ms(r(hours=0.75), C_AT, NOW) == 15 * 60 * 1000, ex.novig_take_ttl_ms(r(hours=0.75), C_AT, NOW))
ok("under 40 min out -> fill-or-kill (rest_bid's 10-minute minimum)", ex.novig_take_ttl_ms(r(hours=0.65), C_AT, NOW) is None)
ok("30 h out -> capped at the runner's 24 h GTT limit", ex.novig_take_ttl_ms(r(hours=30), C_AT, NOW) == 24 * 3600 * 1000)
ok("DOGS and R1 unchanged (fill-or-kill)",
   ex.novig_take_ttl_ms(r(lane="dogs", source="dogs"), C_AT, NOW) is None
   and ex.novig_take_ttl_ms(r(lane="r1", source="r1"), C_AT, NOW) is None)
ok("no alert price -> fill-or-kill (never guessed)", ex.novig_take_ttl_ms(r(alert=None), C_AT, NOW) is None)
ok("no start -> fill-or-kill", ex.novig_take_ttl_ms(dict(r(), play={"source": "rules"}), C_AT, NOW) is None)
ok("unreadable limit -> fill-or-kill", ex.novig_take_ttl_ms(r(), None, NOW) is None)
ok("the lane list is exactly what Peter approved", ex.GTT_TAKE_LANES == ("rules", "board", "12k"))
SRC = open("executor.py", encoding="utf-8").read()
ok("the sent note gives the 30-minute cutoff for these lanes", "(30 min before the start; Peter, Dec 10)" in SRC)

print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)

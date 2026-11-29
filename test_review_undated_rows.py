#!/usr/bin/env python3
"""Undated ledger rows are dated by their own timestamps, not charged to every day (Peter, Nov 29).

MEASURED: 16 of 99 stored rows had no decided_utc, all from Nov 13-17, and the `d_et in (None, today)`
rule charged them to Nov 29 - $3,225.61 against the $3,000 daily stop, refusing Lane 1's Titans/Jaguars
Under 48.5. Every one of them carried run_start_utc and alert_utc. OFFLINE."""
import sys
from datetime import datetime, timedelta
import executor as ex
import liquidity_monitor as lm

OK, BAD = [], []
def ck(n, got, want):
    (OK if got == want else BAD).append(n); print(("  ok   " if got == want else "  FAIL ") + f"{n}: got {got!r} want {want!r}")

today = datetime.now(lm.ET)
old = (today - timedelta(days=14)).astimezone(ex.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
now = today.astimezone(ex.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def leg(oid, stake): return {"status": "placed", "order_id": oid, "book": "novig", "asked_stake": stake}
def run(rows):
    ex.NONPX["today"] = 0.0
    ex._account_rows(rows, {}, {}, set(), {}, {})
    return round(ex.NONPX["today"], 2)

ck("a 14-day-old row with only run_start_utc is NOT charged today",
   run([{"key": "a", "run_start_utc": old, "alert_utc": old, "live_order": leg("o1", 389.85)}]), 0.0)
ck("a row with only alert_utc is dated by it too",
   run([{"key": "b", "alert_utc": old, "live_order": leg("o2", 200.0)}]), 0.0)
ck("decided_utc still wins when present (dated today -> charged)",
   run([{"key": "c", "decided_utc": now, "run_start_utc": old, "live_order": leg("o3", 250.0)}]), 250.0)
ck("a row dated today by run_start_utc IS charged",
   run([{"key": "d", "run_start_utc": now, "live_order": leg("o4", 300.0)}]), 300.0)
ck("FAIL CLOSED: a row with NO timestamp at all is still charged today",
   run([{"key": "e", "live_order": leg("o5", 212.0)}]), 212.0)
ck("an unparseable timestamp falls through, and with nothing else is charged",
   run([{"key": "f", "decided_utc": "garbage", "live_order": leg("o6", 100.0)}]), 100.0)
ck("the production shape: old undated rows no longer trip the stop",
   run([{"key": f"k{i}", "run_start_utc": old, "alert_utc": old, "live_order": leg(f"x{i}", 215.0)} for i in range(16)]
       + [{"key": "today1", "decided_utc": now, "live_order": leg("t1", 300.0)}]), 300.0)
print(f"\nPASS {len(OK)}   FAIL {len(BAD)}")
sys.exit(1 if BAD else 0)

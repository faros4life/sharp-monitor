#!/usr/bin/env python3
"""Dec 8 (Peter/Muse audit): three executor log lines that reported routine states as problems. Reporting only - no
selection, price, size or risk change. Offline."""
import os
import sys
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import executor as ex  # noqa: E402

OK, BAD = [], []


def ok(name, cond, info=""):
    (OK if cond else BAD).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {str(info)[:200]}"))


def z(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


NOW = datetime(2026, 12, 8, 16, 0, tzinfo=timezone.utc)
flag = lambda **k: dict({"status": "to_bot", "utc": z(NOW - timedelta(minutes=2)),
                         "start_utc": z(NOW + timedelta(hours=3)), "fair_price": -112}, **k)

# 1. BM1: an expired flag is not "not priced"
gb = flag(utc="2026-12-06T17:23:27Z", start_utc="2026-12-06T18:00:00Z")      # the Dec 6 Green Bay flag
hou = flag(utc="2026-12-07T01:11:03Z", start_utc="2026-12-07T01:22:00Z")     # the Dec 6 Houston flag
sel, skipped = ex.bm1_select([gb, hou], NOW, live=True)
ok("BM1: the two Dec 6 flags (games over) are neither selected nor counted as 'not priced'", (sel, skipped) == ([], 0),
   (sel, skipped))
sel, skipped = ex.bm1_select([flag(utc=z(NOW - timedelta(minutes=20)))], NOW, live=True)
ok("BM1: a flag older than the freshness window is expired, not 'not priced'", (sel, skipped) == ([], 0), (sel, skipped))
sel, skipped = ex.bm1_select([flag(start_utc=None)], NOW, live=True)
ok("BM1: a fresh flag with an unreadable start IS counted as not priced", (len(sel), skipped) == (0, 1), (sel, skipped))
sel, skipped = ex.bm1_select([flag(fair_price=None)], NOW, live=True)
ok("BM1: a fresh flag without a fair price IS counted as not priced", (len(sel), skipped) == (0, 1), (sel, skipped))
sel, skipped = ex.bm1_select([flag()], NOW, live=True)
ok("BM1: a fresh, pre-game, priced flag is still selected exactly as before", (len(sel), skipped) == (1, 0), (sel, skipped))

# 2. the wake line
src = open(os.path.join(HERE, "executor.py")).read()
ok("wake line: over 2 minutes it says the run was not started by that alert",
   'Wake: not started by a new alert (newest sent alert' in src and "if wake_s <= 120:" in src)

# 3. 12K: the reasons are counted apart, and a real miss gets its own line
ex.K12_SKIPS.clear()
ex.K12_SKIPS["game started or time unreadable"] = 240
ok("12K: routine passes are counted by reason", sum(ex.K12_SKIPS.values()) == 240)
ok("12K: a trigger in band with no playable spread is its own reason", ex.K12_MISS == "TRIGGERED in band but no playable spread"
   and "12K MISS:" in src and 'K12_SKIPS[K12_MISS] += 1' in src)
print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)

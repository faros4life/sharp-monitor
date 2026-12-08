#!/usr/bin/env python3
"""dogs_wake.py (Dec 8): a fresh DOGS trigger starts the executor at once. Offline."""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dogs_wake as dw  # noqa: E402
import executor as ex  # noqa: E402

OK, BAD = [], []


def ok(name, cond, info=""):
    (OK if cond else BAD).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {str(info)[:200]}"))


def z(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


NOW = datetime(2026, 12, 8, 13, 8, 0, tzinfo=timezone.utc)
START = NOW + timedelta(hours=10, minutes=52)


def row(**kw):
    r = {"alerted_utc": z(NOW - timedelta(seconds=42)), "league": "NHL", "game": "Philadelphia vs Winnipeg",
         "market": "moneyline", "side": "Philadelphia", "price_american": 127, "book": "kalshi",
         "new_money": 27416, "start_utc": z(START), "line": None}
    r.update(kw)
    return r


# the real Dec 8 case
ok("the Dec 8 Philadelphia +127 print wakes the executor", len(dw.fresh_dogs([row()], NOW)) == 1,
   ex.dogs_select([row()], NOW))
ok("a print older than the wake window does not wake (it already had its runs)",
   dw.fresh_dogs([row(alerted_utc=z(NOW - timedelta(minutes=dw.WINDOW_MIN + 1)))], NOW) == [])
ok("a print the lane would not take does not wake: favourite (-120)", dw.fresh_dogs([row(price_american=-120)], NOW) == [])
ok("... money outside $25-50k", dw.fresh_dogs([row(new_money=60000)], NOW) == [])
ok("... a sharp-tagged print", dw.fresh_dogs([row(sharp_agree=True)], NOW) == [])
ok("... a total (DOGS is spreads and moneylines)", dw.fresh_dogs([row(market="total", side="Over")], NOW) == [])
earlier = row(alerted_utc=z(NOW - timedelta(hours=3)), new_money=80000)   # first print, does not qualify
ok("... not the first print for its game+market+side (the lane's own first-print rule)",
   dw.fresh_dogs([earlier, row()], NOW) == [])
ok("inside the executor's lead window (60 min): no wake, it would be refused",
   dw.fresh_dogs([row(start_utc=z(NOW + timedelta(minutes=40)))], NOW) == [])
ok("a started game: no wake", dw.fresh_dogs([row(start_utc=z(NOW - timedelta(minutes=5)))], NOW) == [])

d = tempfile.mkdtemp()
cwd = os.getcwd()
os.chdir(d)
p = os.path.join(d, "alerts.json")
json.dump({"alerts": [row()]}, open(p, "w"))
ok("main(): writes the wake flag when there is a fresh trigger", dw.main(NOW, p) == 1 and os.path.exists(dw.FLAG))
os.remove(dw.FLAG)
json.dump({"alerts": [row(price_american=-120)]}, open(p, "w"))
ok("main(): no flag when there is none", dw.main(NOW, p) == 0 and not os.path.exists(dw.FLAG))
open(p, "w").write("{broken")
ok("main(): an unreadable feed never raises and never wakes", dw.main(NOW, p) == 0 and not os.path.exists(dw.FLAG))
os.chdir(cwd)

Y = open(os.path.join(HERE, ".github/workflows/liquidity-monitor.yml")).read()
i_c, i_w = Y.index("Commit state and alerts"), Y.index("python3 dogs_wake.py")
ok("workflow: the wake runs AFTER the feed is committed (the executor must see the new print)", i_c < i_w)
ok("workflow: it dispatches the executor only when the flag exists",
   "if [ -f wake_executor_dogs ]; then" in Y and "gh workflow run executor-dry-run.yml --ref main" in Y)
ok("workflow: the job may start other workflows (actions: write) - without it the dispatch is refused",
   "actions: write" in Y.split("jobs:")[0])
src = open(os.path.join(HERE, "dogs_wake.py")).read()
ok("dogs_wake places nothing and changes no rule (no order path, no registry write)",
   all(s not in src for s in ("place(", "submit", "registry.", "live_stake", "dogs_gate(")))
print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)

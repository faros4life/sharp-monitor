#!/usr/bin/env python3
"""Dec 8 (Peter): Lane 1's feed runs 24/7; manual Hard Rock alerts (HR1, the edge ping) and the recaps stay 6 AM-midnight
New York time. Bot plays are never held. Offline."""
import os
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sharp_monitor as sm  # noqa: E402

OK, BAD = [], []


def ok(name, cond, info=""):
    (OK if cond else BAD).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {str(info)[:200]}"))


def at(h, m=0):   # New York time on Dec 8, 2026 (UTC-5)
    return datetime(2026, 12, 8, (h + 5) % 24, m, tzinfo=timezone.utc) if h + 5 < 24 else \
        datetime(2026, 12, 9, (h + 5) % 24, m, tzinfo=timezone.utc)


ok("3:00 AM ET is quiet (manual alerts held)", sm.manual_quiet(at(3)) is True)
ok("12:30 AM ET is quiet", sm.manual_quiet(at(0, 30)) is True)
ok("5:59 AM ET is quiet", sm.manual_quiet(at(5, 59)) is True)
ok("6:00 AM ET is not quiet (manual alerts flow again)", sm.manual_quiet(at(6)) is False)
ok("11:30 PM ET is not quiet", sm.manual_quiet(at(23, 30)) is False)
ok("the manual window starts at 6 AM ET", sm.MANUAL_START_ET == 6)

src = open(os.path.join(HERE, "sharp_monitor.py")).read()
ok("HR1 pushes are held when quiet, and logged (not sent = not a play)",
   "if hr1_ok and manual_quiet():" in src and '"source": "night_not_pushed"' in src and '"play": False, "sent": False' in src)
ok("the Hard Rock edge ping is held when quiet", "if hr_ev and manual_quiet():" in src)
ok("the daily and Monday recaps wait for the morning",
   "if not manual_quiet(n):   # Dec 8: the feed now polls 24/7; the once-a-day recap" in src
   and "if not manual_quiet(n):   # Dec 8: the Monday recap" in src)
ok("bot (Lane 1 LIVE) pushes are never held by the quiet window", "p1_ok and manual_quiet" not in src
   and "if p1_ok and manual" not in src)

Y = open(os.path.join(HERE, ".github/workflows/sharp-monitor.yml")).read()
ok("workflow: the feed polls 24/7 (ACTIVE_START_ET 0)", 'ACTIVE_START_ET: "0"' in Y)
print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)

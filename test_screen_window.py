#!/usr/bin/env python3
"""Dec 9 (Peter: "Yes for all"): the Odds Screen shows games 48h ahead; alerts, the Hard Rock scanner and every lane
keep their 24h window (Lane 1 blocks only 12-24h as paper, so alerting further out would add live scope). Offline."""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sharp_monitor as sm  # noqa: E402

OK, BAD = [], []


def ok(name, cond, info=""):
    (OK if cond else BAD).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {str(info)[:200]}"))


ok("the screen window is 48h", sm.SCREEN_LOOKAHEAD_H == 48.0, sm.SCREEN_LOOKAHEAD_H)
ok("the alert window is unchanged at 24h", sm.LOOKAHEAD_H == 24.0, sm.LOOKAHEAD_H)
src = open(os.path.join(HERE, "sharp_monitor.py")).read()
calls = re.findall(r'commenceTimeTo": iso\(n \+ timedelta\(hours=(\w+)\)\)', src)
ok("both upstream reads (which sports, and their odds) fetch the 48h screen window",
   calls.count("SCREEN_LOOKAHEAD_H") == 2 and "LOOKAHEAD_H" not in calls, calls)
i_screen = src.index("odds_screen.add(cfg[\"label\"], ev, lines")
i_cut = src.index('if parse_iso(ev["commence_time"]) > n + timedelta(hours=LOOKAHEAD_H):')
i_vals = src.index("vals = sharp_values(lines)", i_screen)
i_scan = src.index("hr_scanner.scan(", i_screen)
ok("a 24-48h game reaches the Odds Screen first ...", i_screen < i_cut)
ok("... and is cut BEFORE any alert value, the Hard Rock scanner or a lane sees it", i_cut < i_vals < i_scan)
ok("the cut skips the rest of the game's processing", src[i_cut:i_cut + 200].split("\n")[1].strip().startswith("continue"))
ok("the screen's note says 48 hours", "other sports: next 48 hours" in open(os.path.join(HERE, "odds/index.html")).read())
print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)

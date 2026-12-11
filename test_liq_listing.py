"""Dec 11 false alarm: ProphetX 'missing' on the latest 6 liquidity alerts while the monitor read it 11 of 11 games.
A book is judged only on alerts for games it lists (prices_by_book); a real break still alarms."""
import sys
from datetime import datetime, timedelta, timezone

import lane_watch as lw

R = []


def ok(n, c, g=None):
    R.append(bool(c))
    print(("PASS  " if c else "FAIL  ") + n + ("" if c else f"   got: {g}"))


now = datetime(2026, 12, 11, 17, 30, tzinfo=timezone.utc)


def al(m, books, listed, mk="spread"):
    return {"alerted_utc": (now - timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ"), "league": "NHL", "market": mk,
            "book": "kalshi", "depth_by_book": {b: {} for b in books},
            "prices_by_book": {b: {} for b in listed}}


ALL3 = ["kalshi", "novig", "prophetx"]
# today's shape: newest alerts on games ProphetX does not list, older ones it lists and reads
today = [al(5, ["kalshi", "novig"], ["kalshi", "novig"], "moneyline"), al(30, ["kalshi", "novig"], ["kalshi", "novig"], "moneyline"),
         al(45, ["kalshi"], ["kalshi", "novig", "prophetx"]), al(55, ["kalshi", "novig"], ALL3),
         al(180, ALL3, ALL3, "moneyline"), al(200, ALL3, ALL3, "moneyline"), al(250, ["kalshi", "novig"], ALL3),
         al(260, ["kalshi", "novig"], ALL3)]
r, j = lw.liq_reasons(today, now)
ok("unlisted games do not make ProphetX 'missing' (it read 2 of the 6 it lists)", not r, (r, j))
broken = [al(m, ["kalshi", "novig"], ALL3, "moneyline") for m in (5, 20, 40, 60, 80, 100)]
r, j = lw.liq_reasons(broken, now)
ok("a real break still alarms: 6 listed games, no ProphetX depth", any(x.startswith("prophetx") for x in r), (r, j))
old = [dict(a, prices_by_book=None) for a in broken]
r, j = lw.liq_reasons(old, now)
ok("alerts with no stored quotes are judged as before", any(x.startswith("prophetx") for x in r), (r, j))
print(f"\n{sum(R)} passed, {len(R) - sum(R)} failed")
sys.exit(0 if all(R) else 1)

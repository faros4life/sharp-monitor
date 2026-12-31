#!/usr/bin/env python3
"""BEST PRICE FOR ONE TEAM'S SPREAD OR ONE GAME'S TOTAL, ALTERNATE LINES INCLUDED (Dec 25, 2026; Peter: "Find me best odds for bengals at -7 or
better"). Manual only. Reads one game once (a few Odds API credits); places, stores and sends nothing. Public prices only.
LQ_TEAM = part of the team name, LQ_SPORT = NFL/NBA/..., LQ_LINE = the worst line wanted (-7 also shows -6.5, -6 ...);
u139.5 / o139.5 = the game total (u139.5 also shows 140, 140.5 ...)."""
import os
import sys
from datetime import datetime, timezone

import clv_std
import toa

BOOKS = "hardrockbet,novig,prophetx,kalshi,polymarket_us,fanduel,draftkings,betmgm,espnbet,pinnacle"
US = {"polymarket_us": "polymarket.us"}


def am(d):
    return round((d - 1) * 100) if d >= 2 else round(-100 / (d - 1))


def net(book, dec):
    """After the venue's fee; None when the fee is not known (then only the shown price is printed)."""
    try:
        import sharp_monitor as sm
        if book == "prophetx":
            p = 1 / dec
            return 1 / (p * (1 + sm.PX_TAKER * (1 - p)))
        return float(clv_std.net_dec(US.get(book, book), dec, coef=sm.NOVIG_TAKER if book == "novig" else None))
    except Exception:
        return None


def rows(ev, team, line, span=4.0):
    """[(line, book, shown dec, net dec or None, last_update)] for the team (or Over / Under) at `line` or up to `span` points
    better: a higher number for a team or an Under, a lower one for an Over."""
    lo, hi = (line - span, line) if team.lower() == "over" else (line, line + span)
    out = {}
    for bk in ev.get("bookmakers") or []:
        for m in bk.get("markets") or []:
            for o in m.get("outcomes") or []:
                if team.lower() not in str(o.get("name")).lower() or o.get("point") is None or not o.get("price"):
                    continue
                p, d = float(o["point"]), float(o["price"])
                k = (p, bk["key"])
                if lo <= p <= hi and (k not in out or d > out[k][2]):
                    out[k] = (p, bk["key"], d, net(bk["key"], d), m.get("last_update"))
    return sorted(out.values(), key=lambda r: (-r[0] if team.lower() == "over" else r[0], -(r[3] or r[2])))


def want(text):
    """('Over' | 'Under' | None, number) from '-7', 'u139.5', 'o 47'."""
    s = text.strip().lower()
    side = {"o": "Over", "u": "Under"}.get(s[:1])
    return side, float(s.lstrip("overund ") if side else s)


def main():
    team, sport = os.environ["LQ_TEAM"].strip(), toa.SPORT[os.environ["LQ_SPORT"].strip().upper()]
    side, line = want(os.environ["LQ_LINE"])
    now = datetime.now(timezone.utc)
    evs = [e for e in toa._get(f"/sports/{sport}/events", {}) if team.lower() in (e["home_team"] + e["away_team"]).lower()
           and toa._tp(e["commence_time"]) > now]
    if not evs:
        print("QUOTE no upcoming game found")
        return 1
    e = min(evs, key=lambda x: x["commence_time"])
    ev = toa._get(f"/sports/{sport}/events/{e['id']}/odds", {"bookmakers": BOOKS, "markets": "totals,alternate_totals" if side else "spreads,alternate_spreads", "oddsFormat": "decimal"})
    print(f"QUOTE {e['away_team']} @ {e['home_team']} {e['commence_time']} read {now:%H:%M}Z; books {[b['key'] for b in ev.get('bookmakers') or []]}")
    for p, b, d, n, t in rows(ev, side or team, line):
        print(f"QUOTE {f'{side} {p:g}' if side else f'{p:+g}'} {b} shown {am(d):+d} net {f'{am(n):+d}' if n else 'n/a'} updated {t}")
    print(f"QUOTE credits {toa.METER['credits']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

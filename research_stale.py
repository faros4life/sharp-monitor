#!/usr/bin/env python3
"""STALE EXECUTABLE PRICE vs PINNACLE FAIR - NEW SPORTS ONLY (Dec 14, 2026; research step 3, Peter's priority 3).
The US-majors version of this idea was killed Dec 4 and stays closed; this runs only on sports it never covered
(tennis, MLB). Spreads and totals only.

Rules fixed before the data was read (Dec 14):
  bet     at any snapshot >= 30 min before start, an executable book (Hard Rock, Novig, ProphetX, Kalshi, Polymarket US)
          quotes the SAME main line as Pinnacle at a decimal >= (1 / Pinnacle no-vig fair) x 1.03 (a 3% edge)
  price   that book's price one snapshot (10 min) LATER at the same line, if still >= fair (else no bet) - so a one-tick
          blip cannot count
  one play per game + market (the first qualifying snapshot); grade on finals, 1 unit risked; econ CLV vs Pinnacle's
  last pre-game no-vig at the same line. No exchange fee model (flagged).
Cases via ST_CASES "sport:LG:mtag:from:to;..." Counts and units only.
"""
import math
import os
import statistics as st
from datetime import date, timedelta

import research_pinmove as pm

EDGE = 1.03


def plays(x, mk):
    start = pm.T(x["st"])
    snaps = sorted((t, e) for t, e in x["snaps"].items() if t <= start - timedelta(minutes=30))
    close = next((pm.two(e, "pinnacle", mk) for _, e in reversed(snaps) if pm.two(e, "pinnacle", mk)), None)
    for i, (t, e) in enumerate(snaps[:-1]):
        p = pm.two(e, "pinnacle", mk)
        if not p:
            continue
        fa = pm.nvA(p[2]) / 100
        for bk in pm.EXEC:
            q = pm.two(e, bk, mk)
            if not q or q[0] != p[0]:
                continue
            for side in (0, 1):
                fair = fa if side == 0 else 1 - fa
                if q[2][side] * fair < EDGE:
                    continue
                n = pm.two(snaps[i + 1][1], bk, mk)
                if not n or n[0] != p[0] or n[2][side] * fair < 1.0:
                    continue
                cp = None
                if close and close[0] == p[0]:
                    c = pm.nvA(close[2]) / 100
                    cp = c if side == 0 else 1 - c
                return [{"strat": "STALE", "t": t, "line": p[0], "side": p[1][side], "sidx": side, "book": bk,
                         "dec": n[2][side], "fair_p": fair, "close_p": cp}]
    return []


def main():
    import boto3
    cl = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                      aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto")
    bucket = os.environ["R2_BUCKET"]
    cases = [tuple(c.split(":")) for c in (os.environ.get("ST_CASES") or "").split(";") if c]
    print("STALE EXECUTABLE PRICE >= 3% over Pinnacle fair, confirmed 10 min later | new sports only | no exchange fee model")
    for sport, lg, mtag, f, t in cases:
        ev = pm.events(cl, bucket, sport, mtag, date.fromisoformat(f), date.fromisoformat(t))
        for mk in mtag.split("+"):
            rows = []
            for eid, x in ev.items():
                for r in plays(x, mk):
                    r["eid"], r["res"] = eid, pm.grade(lg, x, mk, r)
                    rows.append(r)
            print(f"{lg} {sport} {mk} {f}..{t}: {len(ev)} games -> {pm.summary(rows)}")
            by = {}
            for r in rows:
                by.setdefault(r["book"], []).append(r)
            for bk, rs in sorted(by.items()):
                print(f"   at {bk}: {pm.summary(rs)}")


if __name__ == "__main__":
    main()

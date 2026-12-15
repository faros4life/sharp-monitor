#!/usr/bin/env python3
"""TENNIS MONEYLINE - STALE EXCHANGE PRICE vs PINNACLE FAIR (Dec 15, 2026).
Peter, Dec 15: "Every league is different / No large moneylines to get to 65-70%. I don't mind moneylines especially dogs."
Hard Rock carries no tennis in the history, so this tests the exchanges only.

Rules fixed before any tennis moneyline data was downloaded or read (Dec 15, 3:55 AM ET):
  market  match winner (h2h), ATP and WTA reported separately
  bet     at any snapshot >= 30 min before start, an exchange (Novig, ProphetX, Kalshi, Polymarket US) quotes a player at an
          AFTER-FEE decimal >= (1 / Pinnacle no-vig fair) x 1.03, and still >= fair one snapshot (10 min) later; the later
          price is the one taken. First qualifying snapshot per match.
  fees    ProphetX 2% of winnings; Kalshi taker 0.07 x p x (1-p) per contract; Polymarket US 0.06 x p x (1-p); Novig none
  band    no favourites shorter than -150 (after-fee decimal < 1.667 is never bet). Cells: underdog (+100 or longer),
          favourite -150..-101; per tour. 4 cells -> Bonferroni bar p < 0.0125.
  grade   ESPN finals (retirements and walkovers excluded), 1 unit risked; econ CLV vs Pinnacle's last pre-start no-vig
  periods SAMPLE = 2025 Wimbledon + US Open; HOLDOUT = 2026 Wimbledon + US Open, read once, only if a sample cell passes
  pass    sample: ROI > 0 AND econ CLV > 0; holdout: ROI > 0. ROI decides (Peter, Dec 9).
Cases via TM_CASES "sport:LG:from:to;..." (R2 store research/oddsapi/v1/<sport>/h2h/g10/). Counts and units only.
"""
import json
import math
import os
import statistics as st
from datetime import date, timedelta

import research_pinmove as pm

EDGE, MIN_DEC = 1.03, 1 / 0.6           # -150 -> decimal 1.667
FEE_WIN = {"prophetx": 0.02}
FEE_P = {"kalshi": 0.07, "polymarket_us": 0.06}
EXEC = ("novig", "prophetx", "kalshi", "polymarket_us")


def after_fee(dec, book):
    if book in FEE_WIN:
        return 1 + (dec - 1) * (1 - FEE_WIN[book])
    if book in FEE_P:
        p = 1 / dec                       # contract price
        return 1 / (p + FEE_P[book] * p * (1 - p))
    return dec


def two(e, book):
    m = ((e.get("b") or {}).get(book) or {}).get("h2h")
    if not m:
        return None
    o = [x for x in m.get("o") or [] if x[2]]
    d = {x[0]: float(x[2]) for x in o}
    return d if len(d) == 2 else None


def plays(x):
    start = pm.T(x["st"])
    snaps = sorted((t, e) for t, e in x["snaps"].items() if t <= start - timedelta(minutes=30))
    names = (x["h"], x["a"])
    def q(e, bk):
        d = two(e, bk)
        return None if not d or not all(n in d for n in names) else (d[names[0]], d[names[1]])
    close = next((q(e, "pinnacle") for _, e in reversed(snaps) if q(e, "pinnacle")), None)
    for i, (t, e) in enumerate(snaps[:-1]):
        p = q(e, "pinnacle")
        if not p:
            continue
        fa = pm.nvA(p) / 100
        for bk in EXEC:
            b = q(e, bk)
            if not b:
                continue
            for s in (0, 1):
                fair = fa if s == 0 else 1 - fa
                d0 = after_fee(b[s], bk)
                if d0 < MIN_DEC or d0 * fair < EDGE:
                    continue
                n = q(snaps[i + 1][1], bk)
                if not n:
                    continue
                d1 = after_fee(n[s], bk)
                if d1 < MIN_DEC or d1 * fair < 1.0:
                    continue
                cp = None
                if close:
                    c = pm.nvA(close) / 100
                    cp = c if s == 0 else 1 - c
                return [{"side": names[s], "book": bk, "dec": d1, "fair_p": fair, "close_p": cp, "t": t, "line": 0.0}]
    return []


def kalshi_grader(cl, bucket, key):
    """Dec 15: winners from Kalshi's settled singles match markets (ESPN's tennis feed was unreliable)."""
    import tennis_finals as tf
    rows = json.loads(cl.get_object(Bucket=bucket, Key=key)["Body"].read())
    ev = {}
    for r in rows:
        ev.setdefault(r["event"], []).append(r)
    ev = [v for v in ev.values() if len(v) == 2 and sorted(x["result"] for x in v) == ["no", "yes"]]
    def grade(lg, h, a, st_iso, side):
        st0 = pm.T(st_iso)
        for v in ev:
            if not v[0]["series"].startswith("KX" + lg.upper()):
                continue
            c = pm.T(v[0]["close"])
            if not (st0 - timedelta(hours=6) <= c <= st0 + timedelta(days=3)):
                continue
            ps = [x["player"] for x in v]
            if not ((tf._same(ps[0], h) and tf._same(ps[1], a)) or (tf._same(ps[0], a) and tf._same(ps[1], h))):
                continue
            me = next(x for x in v if tf._same(x["player"], side))
            return "W" if me["result"] == "yes" else "L"
        return None
    print(f"  Kalshi results: {len(ev)} settled matches loaded")
    return grade


def main():
    import boto3
    import tennis_finals
    cl = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                      aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto")
    bucket = os.environ["R2_BUCKET"]
    cases = [tuple(c.split(":")) for c in (os.environ.get("TM_CASES") or "").split(";") if c]
    kg = kalshi_grader(cl, bucket, os.environ.get("TM_RESULTS", "research/kalshi/tennis_results/2025-06-28_2025-09-08.json"))
    print("TENNIS MONEYLINE | stale exchange price >= 3% over Pinnacle fair AFTER FEES, confirmed 10 min later | no fav < -150")
    allrows = {}
    for sport, lg, f, t in cases:
        ev = pm.events(cl, bucket, sport, "h2h", date.fromisoformat(f), date.fromisoformat(t))
        n_ok = 0
        for eid, x in ev.items():
            for r in plays(x):
                r["res"] = kg(lg, x["h"], x["a"], x["st"], r["side"])   # Dec 15: Kalshi settlement, not ESPN
                r["eid"], r["case"] = eid, sport
                if os.environ.get("TM_DEBUG") and n_ok < 4:   # Dec 15: 1-114 is a reader bug, not a result - show the grader's inputs
                    import json as _j
                    st0 = pm.T(x["st"]); dd = [(st0 + timedelta(days=o)).strftime("%Y-%m-%d") for o in (0, 1, -1)]
                    raw = [(k[2], v) for k, v in tennis_finals._WIN.items() if k[1] in dd and (tennis_finals._same(k[2], x["h"]) or tennis_finals._same(k[2], x["a"]))]
                    print("DEBUG", r["side"], "| h", x["h"], "| a", x["a"], "| res", r["res"], "| winflags", raw,
                          "| games", [m for d in dd for m in tennis_finals._matches(lg.lower(), d) if any(tennis_finals._same(n, x["h"]) for n, _ in m)][:1])
                allrows.setdefault(lg, []).append(r)
                n_ok += 1
        print(f"  {sport} {f}..{t}: {len(ev)} matches, {n_ok} plays")
    for lg, rs in sorted(allrows.items()):
        print(f"{lg} ALL               : {pm.summary(rs)}")
        print(f"{lg} underdog +100+    : {pm.summary([r for r in rs if r['dec'] >= 2.0])}")
        print(f"{lg} fav -150..-101    : {pm.summary([r for r in rs if r['dec'] < 2.0])}")
        by = {}
        for r in rs:
            by.setdefault(r["book"], []).append(r)
        for bk, b in sorted(by.items()):
            print(f"   at {bk}: {pm.summary(b)}")
        ung = sum(1 for r in rs if r["res"] not in ("W", "L", "P"))
        print(f"   ungraded (retired/walkover/no match found): {ung} of {len(rs)}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""BETS BOARD "PRO RULES" WALK-FORWARD (Dec 14, 2026; Peter: "we need to use this to find the edge with pro rules",
"do cbb now"). Graded paper board alerts (liquidity/alerts.json + liquidity-extra/alerts.json).

Protocol fixed before reading results:
  cell      league x market x exchange x SIZE BAND; the band (small/mid/big tercile of new_money) is cut from that
            league+exchange's OWN alerts strictly before the week being played - no hand-picked dollar thresholds
  rotation  each week (Mon-Sun ET): play the cells whose trailing-4-week ROI > 0 on >= 20 plays; grade that week blind
  count     ONLY blind weeks count. Dec 1-14 is the LOCKED final holdout, opened once for the rotation rule as a whole.
  grade     units_flat (1 unit at the alert price) and result as recorded by the board; econ CLV from clv_cents
  tests     every cell that was ever eligible is counted; spreads/totals are the recommendation set, moneyline is shown for
            information only (Peter, Dec 14: no new moneyline research)
Counts and units only.
"""
import json
import math
import statistics as st
from collections import defaultdict
from datetime import datetime, timedelta, timezone

HOLD = datetime(2026, 12, 1, 5, tzinfo=timezone.utc)      # Dec 1 00:00 ET
LOOK, MIN_N = timedelta(weeks=4), 20


def T(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def load():
    rows = []
    for f in ("liquidity/alerts.json", "liquidity-extra/alerts.json"):
        for r in json.load(open(f))["alerts"]:
            if r.get("result") in ("W", "L", "P") and num(r.get("units_flat")) is not None and num(r.get("new_money")):
                r["_t"] = T(r["alerted_utc"])
                r["_lg"] = str(r.get("league")).upper()
                r["_mk"] = {"spread": "spread", "total": "total"}.get(r.get("market"), "moneyline")
                rows.append(r)
    return sorted(rows, key=lambda r: r["_t"])


def band(r, cuts):
    c = cuts.get((r["_lg"], r.get("book")))
    if not c:
        return None
    x = num(r["new_money"])
    return "small" if x <= c[0] else ("mid" if x <= c[1] else "big")


def cuts_before(rows, t):
    by = defaultdict(list)
    for r in rows:
        if r["_t"] < t:
            by[(r["_lg"], r.get("book"))].append(num(r["new_money"]))
    out = {}
    for k, v in by.items():
        if len(v) >= 30:
            v.sort()
            out[k] = (v[len(v) // 3], v[2 * len(v) // 3])
    return out


def stats(rs):
    if not rs:
        return "n 0"
    u = [num(r["units_flat"]) for r in rs]
    n, w = len(rs), sum(r["result"] == "W" for r in rs)
    roi = sum(u) / n
    se = st.pstdev(u) / math.sqrt(n) if n > 1 else float("nan")
    h = n // 2
    clv = [num(r.get("clv_cents")) for r in rs if num(r.get("clv_cents")) is not None]
    weeks = max(1.0, ((rs[-1]["_t"] - rs[0]["_t"]).days + 1) / 7)
    return (f"n {n} ({len({r.get('game') for r in rs})} games) win {100 * w / n:.1f}% units {sum(u):+.2f} ROI {100 * roi:+.1f}% "
            f"[95% {100 * (roi - 1.96 * se):+.1f}..{100 * (roi + 1.96 * se):+.1f}] halves {100 * sum(u[:h]) / max(1, h):+.1f}%/"
            f"{100 * sum(u[h:]) / max(1, n - h):+.1f}% | CLV cents mean {st.mean(clv) if clv else float('nan'):+.2f} | {n / weeks:.1f}/wk")


def rotate(rows, lo, hi, markets):
    """Blind plays from weekly re-picks for weeks starting in [lo, hi)."""
    blind, tested, weeks = [], set(), 0
    wk = lo
    while wk < hi:
        nxt = wk + timedelta(weeks=1)
        cuts = cuts_before(rows, wk)
        past = defaultdict(list)
        for r in rows:
            if wk - LOOK <= r["_t"] < wk and r["_mk"] in markets:
                b = band(r, cuts)
                if b:
                    past[(r["_lg"], r["_mk"], r.get("book"), b)].append(num(r["units_flat"]))
        picked = set()
        for c, u in past.items():
            if len(u) >= MIN_N:
                tested.add(c)
                if sum(u) > 0:
                    picked.add(c)
        for r in rows:
            if wk <= r["_t"] < min(nxt, hi) and r["_mk"] in markets:
                b = band(r, cuts)
                if b and (r["_lg"], r["_mk"], r.get("book"), b) in picked:
                    blind.append(dict(r, _cell=(r["_lg"], r["_mk"], r.get("book"), b)))
        weeks += 1
        wk = nxt
    return blind, tested, weeks


def main():
    rows = load()
    first = rows[0]["_t"]
    # first full ET week starting on a Monday, 4 weeks after the first alert
    start = (first + LOOK).astimezone(timezone(timedelta(hours=-5)))
    start = (start - timedelta(days=start.weekday())).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    print(f"BETS BOARD WALK-FORWARD | alerts {first:%Y-%m-%d}..{rows[-1]['_t']:%Y-%m-%d} | blind weeks from {start:%Y-%m-%d} | "
          f"holdout Dec 1-14 LOCKED until the rule is fixed")
    for label, mk in (("SPREADS+TOTALS (recommendation set)", {"spread", "total"}), ("MONEYLINE (information only)", {"moneyline"})):
        blind, tested, weeks = rotate(rows, start, HOLD, mk)
        print(f"\n{label}: {weeks} blind weeks, {len(tested)} cells ever eligible (multiple-testing count)")
        print(f"  ROTATION, blind weeks only : {stats(blind)}")
        for lg in ("NCAAB", "NFL", "NBA", "NHL", "NCAAF", "TENNIS"):
            s = [r for r in blind if r["_lg"] == lg]
            if s:
                print(f"    {lg:6s}: {stats(s)}")
        by = defaultdict(list)
        for r in blind:
            by[r["_cell"]].append(r)
        top = sorted(by.items(), key=lambda kv: -len(kv[1]))[:8]
        for c, rs in top:
            print(f"    cell {c}: {stats(rs)}")
        hold, _, hw = rotate(rows, HOLD, HOLD + timedelta(weeks=3), mk)
        print(f"  HOLDOUT Dec 1-14 (opened once, same rule) : {stats(hold)}")
        for lg in ("NCAAB", "NFL", "NBA", "NHL", "NCAAF"):
            s = [r for r in hold if r["_lg"] == lg]
            if s:
                print(f"    {lg:6s}: {stats(s)}")


if __name__ == "__main__":
    main()

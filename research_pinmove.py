#!/usr/bin/env python3
"""PINNACLE CONTINUATION vs REVERSAL (Dec 14, 2026; research step 3, Peter's priority 4). Spreads and totals only.

Rules fixed before the data was read (Dec 14):
  event     pre-game (>= 30 min before start), Pinnacle's main line unchanged for the last 60 minutes, and its no-vig % at
            that line moves >= 3.0 pts from its 60-minute low/high (first snapshot that reaches it; causal)
  CONT      bet the side Pinnacle moved TOWARD; REV bets the other side
  price     the best executable book at the SAME line one snapshot (10 min) after the event: Hard Rock, Novig, ProphetX,
            Kalshi, Polymarket US (exchange prices taken as quoted; no fee model - flagged in the report)
  gate      variants: any price / price at Pinnacle's current no-vig fair or better
  one play per game + market + side (first event)
  grade     ESPN finals, 1 unit risked flat; economic CLV vs Pinnacle's last pre-game no-vig at the same line
Data: shared R2 history (oddsapi_hist.py). Window 2024-11-15..2025-02-14; the 2025-26 season is the LOCKED holdout.
This is a different signal from BM1 (no Hard Rock lag condition, a bigger 60-minute move). Counts and units only.
"""
import gzip
import json
import math
import os
import statistics as st
from datetime import date, datetime, timedelta

FROM, TO = date.fromisoformat(os.environ.get("PM_FROM") or "2024-11-15"), date.fromisoformat(os.environ.get("PM_TO") or "2025-02-14")
# PM_CASES "sport:LG:mtag[:from:to];..." - per-case windows (depth runs, new sports). Default: the 3-month breadth sample.
CASES = [tuple(c.split(":")) for c in (os.environ.get("PM_CASES") or
         "basketball_ncaab:NCAAB:totals+spreads;basketball_nba:NBA:totals;icehockey_nhl:NHL:totals;americanfootball_nfl:NFL:totals").split(";") if c]
GRID = os.environ.get("PM_GRID") or "g10"
EXEC = ("hardrockbet", "novig", "prophetx", "kalshi", "polymarket_us")
MOVE, WIN = 3.0, timedelta(minutes=60)


def T(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def two(ev, book, mk):
    """(line key, side names (A, B), decimals (A, B)) for the book's single main line, or None.
    totals: A = Over. spreads: A = home team, line key = home's point."""
    m = ((ev.get("b") or {}).get(book) or {}).get(mk)
    if not m:
        return None
    o = [x for x in m.get("o") or [] if x[1] is not None and x[2]]
    if len(o) != 2:
        return None
    if mk == "totals":
        d = {x[0]: x for x in o}
        if "Over" not in d or "Under" not in d or d["Over"][1] != d["Under"][1]:
            return None
        return float(d["Over"][1]), ("Over", "Under"), (float(d["Over"][2]), float(d["Under"][2]))
    d = {x[0]: x for x in o}
    if ev["h"] not in d or ev["a"] not in d:
        return None
    return float(d[ev["h"]][1]), (ev["h"], ev["a"]), (float(d[ev["h"]][2]), float(d[ev["a"]][2]))


def nvA(decs):
    a, b = 1 / decs[0], 1 / decs[1]
    return 100 * a / (a + b)


def events(cl, bucket, sport, mtag, d0=None, d1=None):
    ev = {}
    day = d0 or FROM
    while day <= (d1 or TO):
        key = f"research/oddsapi/v1/{sport}/{mtag}/{GRID}/{day.isoformat()}.json.gz"
        try:
            d = json.loads(gzip.decompress(cl.get_object(Bucket=bucket, Key=key)["Body"].read()).decode())
        except Exception:
            day += timedelta(days=1)
            continue
        for s in d.get("snaps") or []:
            t = T(s.get("ts") or s["req"])
            for e in s.get("ev") or []:
                x = ev.setdefault(e["id"], {"h": e["h"], "a": e["a"], "st": e["st"], "snaps": {}})
                x["snaps"][t] = e
        day += timedelta(days=1)
    return ev


def plays(x, mk):
    start = T(x["st"])
    snaps = sorted((t, e) for t, e in x["snaps"].items() if t <= start - timedelta(minutes=30))
    pin = [(t, two(e, "pinnacle", mk)) for t, e in snaps]
    out, done = [], set()
    for i, (t, p) in enumerate(pin):
        if not p:
            continue
        L = p[0]
        win = [(t2, q) for t2, q in pin[:i] if t - t2 <= WIN]
        if not win or any((not q) or q[0] != L for _, q in win) or (t - win[0][0]) < WIN - timedelta(minutes=10):
            continue
        cur = nvA(p[2])
        hist = [nvA(q[2]) for _, q in win]
        up, dn = cur - min(hist), max(hist) - cur
        if max(up, dn) < MOVE:
            continue
        toward = 0 if up >= dn else 1                 # side index Pinnacle moved toward (0 = A)
        nxt = snaps[i + 1] if i + 1 < len(snaps) else None
        if not nxt:
            continue
        close = next((q for _, q in reversed(pin) if q), None)
        for strat, side in (("CONT", toward), ("REV", 1 - toward)):
            if (strat, side) in done:
                continue
            best = None
            for bk in EXEC:
                q = two(nxt[1], bk, mk)
                if q and q[0] == L and (best is None or q[2][side] > best[1]):
                    best = (bk, q[2][side])
            if not best:
                continue
            done.add((strat, side))
            fair = cur / 100 if side == 0 else 1 - cur / 100
            cp = None
            if close and close[0] == L:
                c = nvA(close[2]) / 100
                cp = c if side == 0 else 1 - c
            out.append({"strat": strat, "t": t, "line": L, "side": p[1][side], "sidx": side, "book": best[0],
                        "dec": best[1], "fair_p": fair, "close_p": cp})
    return out


def grade(lg, x, mk, r):
    import finals
    if lg in ("ATP", "WTA"):
        import tennis_finals
        side = r["side"]
        line = r["line"] if (mk == "totals" or side == x["h"]) else -r["line"]   # spreads: stored line is the home player's
        return tennis_finals.result(lg.lower(), x["h"], x["a"], x["st"], mk, side, line)
    if mk == "totals":
        return finals.result({"league": lg, "game": f"{x['a']} vs {x['h']}", "start": x["st"], "type": "totals",
                              "side": r["side"], "line": r["line"]})
    # spreads: participant 1 = away in "away vs home"; the stored line is the HOME point
    # participant 1 = away; finals reads "line" as participant 1's handicap = the away point = minus the home point
    return finals.result({"league": lg, "game": f"{x['a']} vs {x['h']}", "start": x["st"], "type": "spreads",
                          "side": "2" if r["sidx"] == 0 else "1", "line": -r["line"]})


def summary(rs):
    rs = [r for r in rs if r["res"] in ("W", "L", "P")]
    if not rs:
        return "n 0"
    u = [(r["dec"] - 1) if r["res"] == "W" else (-1.0 if r["res"] == "L" else 0.0) for r in rs]
    n, w, l = len(rs), sum(r["res"] == "W" for r in rs), sum(r["res"] == "L" for r in rs)
    roi = sum(u) / n
    se = st.pstdev(u) / math.sqrt(n) if n > 1 else float("nan")
    z = sorted(zip(rs, u), key=lambda q: q[0]["t"])
    hf = lambda q: 100 * sum(v for _, v in q) / len(q) if q else float("nan")
    clv = [r["dec"] * r["close_p"] - 1 for r in rs if r.get("close_p")]
    wk = max(1.0, ((z[-1][0]["t"] - z[0][0]["t"]).days + 1) / 7)
    hr = sum(r["book"] == "hardrockbet" for r in rs)
    return (f"n {n} ({len({r['eid'] for r in rs})} games) {w}-{l} win {100 * w / max(1, w + l):.1f}% units {sum(u):+.2f} "
            f"ROI {100 * roi:+.1f}% [95% {100 * (roi - 1.96 * se):+.1f}..{100 * (roi + 1.96 * se):+.1f}] halves "
            f"{hf(z[:n // 2]):+.1f}%/{hf(z[n // 2:]):+.1f}% | econ CLV {100 * st.mean(clv) if clv else float('nan'):+.2f}% "
            f"({len(clv)}/{n}) | {n / wk:.1f}/wk | at Hard Rock {hr}/{n}")


def main():
    import boto3
    cl = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                      aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto")
    bucket = os.environ["R2_BUCKET"]
    tests = 0
    print(f"PINNACLE CONTINUATION / REVERSAL | {FROM}..{TO} | {GRID} | holdout 2025-26 untouched | no exchange fee model")
    for case in CASES:
        sport, lg, mtag = case[:3]
        d0, d1 = (date.fromisoformat(case[3]), date.fromisoformat(case[4])) if len(case) == 5 else (FROM, TO)
        ev = events(cl, bucket, sport, mtag, d0, d1)
        print(f"\n[{lg} window {d0}..{d1}]")
        for mk in mtag.split("+"):
            rows = []
            for eid, x in ev.items():
                for r in plays(x, mk):
                    r["eid"], r["res"] = eid, grade(lg, x, mk, r)
                    rows.append(r)
            print(f"\n{lg} {mk}: {len(ev)} games, {len(rows)} plays")
            for strat in ("CONT", "REV"):
                s = [r for r in rows if r["strat"] == strat]
                print(f"  {strat} any price : {summary(s)}")
                print(f"  {strat} fair+     : {summary([r for r in s if r['dec'] >= 1 / r['fair_p']])}")
                tests += 2
    print(f"\n{tests} tests in this family - a single result needs to clear a Bonferroni bar (p < {0.05 / max(1, tests):.4f}).")


if __name__ == "__main__":
    main()

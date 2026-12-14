#!/usr/bin/env python3
"""BM1 CORE HISTORICAL REPLAY (Dec 14, 2026; research step 1; Peter: "Start with three months of BM1 historical data").

THIS IS NOT BM1. It is BM1's CORE without Board money (condition 1), which has no history before our own capture:
  2  Pinnacle's no-vig % at a total line moves >= 1.5 pts from its 30-minute low/high
  3  Hard Rock's no-vig % at the SAME line is still >= 1.5 pts behind Pinnacle's current
  pre-game only; one play per game-direction (the first trigger, evaluated causally snapshot by snapshot).
Data: The Odds API history, read from the shared R2 store (oddsapi_hist.py) - 10-minute grid, MAIN totals only (the bulk
history endpoint has no alternate lines), so a trigger needs Pinnacle and Hard Rock on the same main number. BM1 live reads
1-minute data and every alternate line, so this sees fewer, later triggers: read the result as conservative.

Rules fixed before the data was read (Dec 14): totals only (no moneylines), NBA / NHL / NFL, window 2024-11-15..2025-02-14.
The 2025-26 season is the LOCKED holdout and is not read here.
Variants: A = Hard Rock's price at the trigger snapshot; B = Hard Rock's price one snapshot (10 min) later at the same line
(no bet if the line moved) - the realistic "you see it and place it" price; each with and without the BM1 fair gate
(Hard Rock's price at Pinnacle's no-vig fair or better). Grade: ESPN finals, 1 unit risked flat, ROI = units / plays.
Economic CLV = Hard Rock decimal x Pinnacle's last pre-game no-vig probability at the same line - 1 (missing = unknown).
Prints counts and units only.
"""
import gzip
import json
import math
import os
import statistics as st
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

SPORTS = {"basketball_nba": "NBA", "icehockey_nhl": "NHL", "americanfootball_nfl": "NFL", "basketball_ncaab": "NCAAB"}
MTAG = {"basketball_ncaab": "totals+spreads"}   # NCAAB: a NEW-sport test of the core (BM1 live excludes college)
FROM, TO = date.fromisoformat(os.environ.get("BC_FROM") or "2024-11-15"), date.fromisoformat(os.environ.get("BC_TO") or "2025-02-14")
GRID = os.environ.get("BC_GRID") or "g10"
MOVE, LAG, WIN_MIN = 1.5, 1.5, 30


def T(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def nv(o, u):
    try:
        a, b = 1 / float(o), 1 / float(u)
        return 100 * a / (a + b)
    except Exception:
        return None


def tot(ev, book):
    m = ((ev.get("b") or {}).get(book) or {}).get("totals")
    if not m:
        return None
    lu = m.get("lu")
    d = {}
    for name, pt, px in m.get("o") or []:
        if pt is not None and px:
            d.setdefault(float(pt), {})[name] = float(px)
    lines = [(L, v) for L, v in d.items() if "Over" in v and "Under" in v]
    if len(lines) != 1:
        return None
    L, v = lines[0]
    return L, v["Over"], v["Under"], lu


def load_days(cl, bucket, sport):
    out = []
    day = FROM
    while day <= TO:
        key = f"research/oddsapi/v1/{sport}/{MTAG.get(sport, 'totals')}/{GRID}/{day.isoformat()}.json.gz"
        try:
            out.append(json.loads(gzip.decompress(cl.get_object(Bucket=bucket, Key=key)["Body"].read()).decode()))
        except Exception:
            pass
        day += timedelta(days=1)
    return out


def series(days):
    """event id -> {"h","a","st", "snaps": [(t, pin, hr)]} across every stored snapshot (an event appears on many days)."""
    ev = {}
    for d in days:
        for s in d.get("snaps") or []:
            t = T(s.get("ts") or s["req"])
            for e in s.get("ev") or []:
                x = ev.setdefault(e["id"], {"h": e["h"], "a": e["a"], "st": e["st"], "snaps": {}})
                x["snaps"][t] = (tot(e, "pinnacle"), tot(e, "hardrockbet"))
    for x in ev.values():
        x["snaps"] = sorted(x["snaps"].items())
    return ev


def triggers(x):
    start = T(x["st"])
    snaps = [(t, p, h) for t, (p, h) in x["snaps"] if t < start]
    out, seen = [], set()
    for i, (t, p, h) in enumerate(snaps):
        if not p or not h or p[0] != h[0]:
            continue
        L, pp = p[0], nv(p[1], p[2])
        hp = nv(h[1], h[2])
        prev = [nv(q[1], q[2]) for (t2, q, _) in snaps[:i] if q and q[0] == L and t - t2 <= timedelta(minutes=WIN_MIN)]
        prev = [v for v in prev if v is not None]
        if not prev or pp is None or hp is None:
            continue
        for side in ("Over", "Under"):
            if side in seen:
                continue
            moved = (pp - min(prev) >= MOVE) if side == "Over" else (max(prev) - pp >= MOVE)
            behind = (hp <= pp - LAG) if side == "Over" else (hp >= pp + LAG)
            if not (moved and behind):
                continue
            seen.add(side)
            fair = pp / 100 if side == "Over" else 1 - pp / 100
            dec_a = h[1] if side == "Over" else h[2]
            nxt = snaps[i + 1] if i + 1 < len(snaps) else None
            dec_b = None
            if nxt and nxt[2] and nxt[2][0] == L:
                dec_b = nxt[2][1] if side == "Over" else nxt[2][2]
            close = None
            for (t2, q, _) in reversed(snaps):
                if q:
                    if q[0] == L:
                        c = nv(q[1], q[2])
                        close = (c / 100 if side == "Over" else 1 - c / 100) if c is not None else None
                    break
            hr_age = (t - T(h[3])).total_seconds() / 60 if h[3] else None
            pin_age = (t - T(p[3])).total_seconds() / 60 if p[3] else None
            out.append({"t": t, "side": side, "line": L, "fair_p": fair, "dec_a": dec_a, "dec_b": dec_b, "close_p": close,
                        "lead_min": (start - t).total_seconds() / 60, "opp_a": h[2] if side == "Over" else h[1],
                        "hr_age": hr_age, "pin_age": pin_age, "pp": pp, "hp": hp})
    return out


def summarize(rows, key):
    rs = [r for r in rows if r.get(key) is not None and r["res"] in ("W", "L", "P")]
    if not rs:
        return "n 0"
    u = [(r[key] - 1) if r["res"] == "W" else (-1.0 if r["res"] == "L" else 0.0) for r in rs]
    w, l, p = (sum(r["res"] == k for r in rs) for k in "WLP")
    n = len(rs)
    roi = sum(u) / n
    se = (st.pstdev(u) / math.sqrt(n)) if n > 1 else float("nan")
    rs_t = sorted(zip(rs, u), key=lambda z: z[0]["t"])
    h1, h2 = rs_t[: n // 2], rs_t[n // 2:]
    half = lambda hh: (sum(z[1] for z in hh) / len(hh)) if hh else float("nan")
    clv = [r[key] * r["close_p"] - 1 for r in rs if r.get("close_p")]
    weeks = max(1.0, ((rs_t[-1][0]["t"] - rs_t[0][0]["t"]).days + 1) / 7)
    games = len({r["eid"] for r in rs})
    return (f"n {n} ({games} games) {w}-{l}-{p} win {100 * w / max(1, w + l):.1f}% units {sum(u):+.2f} ROI {100 * roi:+.1f}% "
            f"[95% {100 * (roi - 1.96 * se):+.1f}..{100 * (roi + 1.96 * se):+.1f}] halves {100 * half(h1):+.1f}% / "
            f"{100 * half(h2):+.1f}% | econ CLV {(100 * st.mean(clv)) if clv else float('nan'):+.2f}% ({len(clv)} of {n} priced) | {n / weeks:.1f}/week")


def main():
    import boto3
    import finals
    cl = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                      aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto")
    bucket = os.environ["R2_BUCKET"]
    allrows = []
    print(f"BM1 CORE (NO Board money - not the full BM1 strategy) | totals | {FROM}..{TO} | {GRID} grid | holdout 2025-26 untouched")
    for sport, lg in SPORTS.items():
        days = load_days(cl, bucket, sport)
        ev = series(days)
        rows = []
        for eid, x in ev.items():
            for tr in triggers(x):
                res = finals.result({"league": lg, "game": f"{x['a']} vs {x['h']}", "start": x["st"], "type": "totals",
                                     "side": tr["side"], "line": tr["line"]})
                rows.append(dict(tr, eid=eid, res=res, lg=lg))
        graded = [r for r in rows if r["res"] in ("W", "L", "P")]
        print(f"\n{lg}: {len(days)} days stored, {len(ev)} games seen, {len(rows)} triggers, {len(graded)} graded")
        for k, lab in (("dec_a", "A  price at trigger      "), ("dec_b", "B  price 10 min later    ")):
            print(f"  {lab}: {summarize(graded, k)}")
            fg = [r for r in graded if r.get(k) and r[k] >= 1 / r["fair_p"]]
            print(f"  {lab[:2]} + fair gate          : {summarize(fg, k)}")
        allrows += graded
    print("\nDIAGNOSTICS (instrument check before any conclusion)")
    flip = [dict(r, dec_o=r["opp_a"], res=("L" if r["res"] == "W" else "W" if r["res"] == "L" else "P")) for r in allrows]
    print(f"  opposite side at Hard Rock (reversal): {summarize(flip, 'dec_o')}")
    for sd in ("Over", "Under"):
        print(f"  A {sd}s only: {summarize([r for r in allrows if r['side'] == sd], 'dec_a')}")
    ages = sorted(r["hr_age"] for r in allrows if r.get("hr_age") is not None)
    pages = sorted(r["pin_age"] for r in allrows if r.get("pin_age") is not None)
    if ages:
        q = lambda a, f: a[min(len(a) - 1, int(f * len(a)))]
        print(f"  Hard Rock quote age at trigger (min): median {q(ages, .5):.0f}, p75 {q(ages, .75):.0f}, p90 {q(ages, .9):.0f}")
        print(f"  Pinnacle quote age at trigger (min): median {q(pages, .5):.0f}, p75 {q(pages, .75):.0f}")
        fresh = [r for r in allrows if r.get("hr_age") is not None and r["hr_age"] <= 10]
        stale = [r for r in allrows if r.get("hr_age") is not None and r["hr_age"] > 10]
        print(f"  A, Hard Rock quote <= 10 min old: {summarize(fresh, 'dec_a')}")
        print(f"  A, Hard Rock quote  > 10 min old: {summarize(stale, 'dec_a')}")
    for r in allrows[:6]:
        print(f"  sample {r['lg']} {r['t'].isoformat()[:16]} {r['side']} {r['line']} HR {r['dec_a']} pin%{r['pp']:.1f} hr%{r['hp']:.1f} "
              f"lead {r['lead_min']:.0f}m res {r['res']}")
    print("\nALL LEAGUES")
    for k, lab in (("dec_a", "A"), ("dec_b", "B")):
        print(f"  {lab}: {summarize(allrows, k)}")
        fg = [r for r in allrows if r.get(k) and r[k] >= 1 / r["fair_p"]]
        print(f"  {lab} + fair gate: {summarize(fg, k)}")
    os.makedirs("research", exist_ok=True)
    with open("research/bm1core_rows.json", "w") as f:
        json.dump([dict(r, t=r["t"].isoformat()) for r in allrows], f, default=str)


if __name__ == "__main__":
    main()

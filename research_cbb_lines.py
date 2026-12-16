#!/usr/bin/env python3
"""Pro-systems tests #9 (CBB big favorites) and #10 (CBB big line moves), registration
research/REGISTRATION_2026-12-15_pro_systems.md (+ amendment A1: data windows). 0 Odds API credits.

Data: R2 Odds API 10-minute history. DISCOVERY = NCAAB 2024-25 (basketball_ncaab/totals+spreads/g10, Nov 15 - Apr 7);
VALIDATION = 2026-10-23 .. 2026-12-14 (basketball_ncaab/spreads/g10), read once. 2025-26 has no stored NCAAB spreads.

#9  Pinnacle closing spread (last pre-game snapshot) -15..-19.5 and -20 or more: favorite ATS at Pinnacle's closing price;
    the dog side reported too.
#10 Pinnacle spread at the last snapshot >= 3h before tip vs the first stored snapshot: moved >= 3 points -> bet the side
    the line moved TO at that snapshot (never the close). Buckets 3-4.5 and 5+. Priced at Pinnacle and at the best
    retail book on the same number (Hard Rock, Novig, ProphetX, Kalshi, Polymarket US) when one is posted.
Graded on ESPN finals. Game-clustered = one bet per game per test. Counts and units only.
"""
import gzip
import json
import math
import os
import random
from datetime import date, datetime, timedelta

import finals
from research_money import after_fee

WINDOWS = {"DISC": ("totals+spreads", date(2024, 11, 15), date(2025, 4, 7)),
           "VAL": ("spreads", date(2026, 10, 23), date(2026, 12, 14))}
RETAIL = ("hardrockbet", "novig", "prophetx", "kalshi", "polymarket_us")


def T(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def spread(e, book):
    """{team: (point, decimal)} main line, both sides on mirrored numbers, or None."""
    m = ((e.get("b") or {}).get(book) or {}).get("spreads")
    if not m:
        return None
    d = {}
    for o in m.get("o") or []:
        if o[1] is not None and o[2] and o[0] not in d:
            d[o[0]] = (float(o[1]), float(o[2]))
    if len(d) != 2:
        return None
    (a, pa), (b, pb) = d.items()
    if abs(pa[0] + pb[0]) > 1e-9:
        return None
    return d


def load(cl, bk, mtag, d0, d1):
    ev = {}
    day = d0
    while day <= d1:
        try:
            d = json.loads(gzip.decompress(cl.get_object(Bucket=bk, Key=f"research/oddsapi/v1/basketball_ncaab/{mtag}/g10/{day.isoformat()}.json.gz")["Body"].read()))
            for s in d.get("snaps") or []:
                t = T(s.get("ts") or s["req"])
                for e in s.get("ev") or []:
                    x = ev.setdefault(e["id"], {"h": e["h"], "a": e["a"], "st": e["st"], "s": {}})
                    x["s"][t] = e
        except Exception:
            pass
        day += timedelta(days=1)
    return ev


def grade(x, team, point):
    s1 = "1" if team == x["a"] else "2"          # finals: line is participant 1's handicap
    return finals.result({"league": "NCAAB", "game": f"{x['a']} vs {x['h']}", "start": x["st"], "type": "spreads",
                          "side": s1, "line": point if s1 == "1" else -point})


def card(rs, label):
    rs = sorted([r for r in rs if r["res"] in ("W", "L", "P")], key=lambda r: r["t"])
    if not rs:
        return f"   {label}: n 0"
    u = [(r["dec"] - 1) if r["res"] == "W" else (-1.0 if r["res"] == "L" else 0.0) for r in rs]
    n, h = len(u), len(u) // 2
    w, l, p = (sum(r["res"] == k for r in rs) for k in "WLP")
    roi = sum(u) / n
    random.seed(5)
    bs = sorted(sum(u[random.randrange(n)] for _ in range(n)) / n for _ in range(400))
    sd = (sum((b - sum(bs) / 400) ** 2 for b in bs) / 400) ** 0.5 or 1e-9
    pval = 0.5 * math.erfc((roi / sd) / math.sqrt(2))
    clv = [r["clv"] for r in rs if r.get("clv") is not None]
    wk = max(1.0, (rs[-1]["t"] - rs[0]["t"]).total_seconds() / 604800)
    return (f"   {label}: n {n} | {w}-{l}-{p} | units {sum(u):+.2f} | ROI {100 * roi:+.1f}% [95% {100 * bs[10]:+.1f}..{100 * bs[389]:+.1f}] "
            f"p {pval:.2g} | halves {100 * sum(u[:h]) / max(1, h):+.1f}%/{100 * sum(u[h:]) / max(1, n - h):+.1f}% | econCLV "
            f"{(100 * sum(clv) / len(clv)) if clv else float('nan'):+.2f}% (cov {len(clv)}/{n}) | {n / wk:.1f}/wk")


def fair_at(sp, team, point):
    """Pinnacle no-vig probability of team at point when Pinnacle is on that exact number."""
    if not sp or team not in sp or abs(sp[team][0] - point) > 1e-9:
        return None
    other = [k for k in sp if k != team][0]
    a, b = 1 / sp[team][1], 1 / sp[other][1]
    return a / (a + b)


def main():
    import boto3
    cl = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                      aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto")
    bk = os.environ["R2_BUCKET"]
    out = {}
    for per, (mtag, d0, d1) in WINDOWS.items():
        ev = load(cl, bk, mtag, d0, d1)
        r9, r10 = [], []
        for eid, x in ev.items():
            start = T(x["st"])
            snaps = sorted((t, e) for t, e in x["s"].items() if t < start)
            pin = [(t, spread(e, "pinnacle"), e) for t, e in snaps]
            pin = [p for p in pin if p[1]]
            if len(pin) < 2:
                continue
            tc, close, _ = pin[-1]
            # #9 big favorites at the close
            fav = min(close, key=lambda k: close[k][0])
            dog = [k for k in close if k != fav][0]
            fp = close[fav][0]
            band = "-20 or more" if fp <= -20 else ("-15..-19.5" if fp <= -15 else None)
            if band:
                for side, tag in ((fav, "FAV"), (dog, "DOG")):
                    r9.append({"t": tc, "eid": eid, "band": band, "side": tag, "dec": close[side][1],
                               "res": grade(x, side, close[side][0]), "clv": None})
            # #10 big moves, bet at the last snapshot >= 3h before tip
            pre = [p for p in pin if (start - p[0]).total_seconds() >= 3 * 3600]
            if len(pre) < 2:
                continue
            t0, op, _ = pre[0]
            tb, now, eb = pre[-1]
            moves = {k: now[k][0] - op[k][0] for k in now if k in op}
            if not moves:
                continue
            team = min(moves, key=lambda k: moves[k])        # the side the line moved TO (its number went down)
            mv = -moves[team]
            if mv < 3:
                continue
            b10 = "5+" if mv >= 5 else "3-4.5"
            pt = now[team][0]
            best = None
            for b in RETAIL:
                q = spread(eb, b)
                d_ = after_fee(q[team][1], b) if q and team in q else None
                if q and team in q and abs(q[team][0] - pt) < 1e-9 and d_ and d_ > 1.01:
                    if best is None or d_ > best[1]:
                        best = (b, d_)
            res = grade(x, team, pt)
            cf = fair_at(close, team, pt)
            for venue, dec in (("PINNACLE", now[team][1]), ("RETAIL", best[1] if best else None)):
                if dec:
                    r10.append({"t": tb, "eid": eid, "band": b10, "venue": venue, "dec": dec, "res": res,
                                "clv": (dec * cf - 1) if cf else None})
        out[per] = (r9, r10)
        print(f"{per}: events {len(ev)}, #9 rows {len(r9)}, #10 rows {len(r10)}")
    k_tests = 4 + 4
    print(f"\nHolm bar {0.05 / k_tests:.2g} (k={k_tests}). DISCOVERY = 2024-25, VALIDATION = 2026 (read once).")
    print("\n#9 CBB BIG FAVORITES (Pinnacle closing spread, Pinnacle closing price)")
    for band in ("-15..-19.5", "-20 or more"):
        for side in ("FAV", "DOG"):
            print(f" {band} {side}")
            for per in ("DISC", "VAL"):
                print(card([r for r in out[per][0] if r["band"] == band and r["side"] == side], per))
    print("\n#10 CBB BIG LINE MOVES (bet the moved-to side at the last snapshot >= 3h before tip)")
    for band in ("3-4.5", "5+"):
        for venue in ("PINNACLE", "RETAIL"):
            print(f" moved {band} pts, {venue} price")
            for per in ("DISC", "VAL"):
                print(card([r for r in out[per][1] if r["band"] == band and r["venue"] == venue], per))


if __name__ == "__main__":
    main()

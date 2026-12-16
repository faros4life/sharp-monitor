#!/usr/bin/env python3
"""Pro-systems test #5 (registration research/REGISTRATION_2026-12-15_pro_systems.md + amendment A2): Pinnacle early
moves (low-limit market, > 24h before start). 0 Odds API credits.

Trigger (frozen): in snapshots more than 24h before start, Pinnacle's main line moves from its first stored value by
>= 1 point (spreads/totals), or stays on the same number while its no-vig probability for one side rises >= 2pp. First
trigger per game and market. Bet the side the move went TO at the NEXT snapshot (>= 10 min later, never the trigger
snapshot) at the best retail price (Hard Rock, Novig, ProphetX, Kalshi, Polymarket US) on Pinnacle's then-current number.
Pass = ROI > 0 at that retail price (not at Pinnacle). Graded on ESPN finals; econ CLV vs Pinnacle's last pre-game no-vig
on the same number. Stores with two periods are DISCOVERY -> VALIDATION (read once); single-period stores are
EXPLORATORY (halves only). Counts and units only.
"""
import gzip
import json
import math
import os
import random
from datetime import date, datetime, timedelta

import finals
from research_money import after_fee   # Dec 16: retail prices after fees (ProphetX 2% of winnings, Kalshi/Polymarket US taker)

RETAIL = ("hardrockbet", "novig", "prophetx", "kalshi", "polymarket_us")
# (label, sport key, store tag, from, to, period, markets, league)
STORES = [
    ("NCAAB spreads", "basketball_ncaab", "totals+spreads", date(2024, 11, 15), date(2025, 4, 7), "DISC", "spreads", "NCAAB"),
    ("NCAAB spreads", "basketball_ncaab", "spreads", date(2026, 10, 23), date(2026, 12, 14), "VAL", "spreads", "NCAAB"),
    ("NCAAB totals", "basketball_ncaab", "totals+spreads", date(2024, 11, 15), date(2025, 4, 7), "DISC", "totals", "NCAAB"),
    ("NCAAB totals", "basketball_ncaab", "totals", date(2025, 11, 15), date(2026, 4, 6), "VAL", "totals", "NCAAB"),
    ("NBA totals", "basketball_nba", "totals", date(2024, 11, 15), date(2025, 2, 14), "EXPL", "totals", "NBA"),
    ("NHL totals", "icehockey_nhl", "totals", date(2024, 11, 15), date(2025, 4, 17), "EXPL", "totals", "NHL"),
    ("NFL totals", "americanfootball_nfl", "totals", date(2024, 11, 16), date(2025, 2, 13), "EXPL", "totals", "NFL"),
    ("MLB totals", "baseball_mlb", "totals+spreads", date(2026, 4, 1), date(2026, 6, 30), "EXPL", "totals", "MLB"),
]


def T(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def line(e, book, mk):
    """{side: (point, decimal)} main line with both sides on the matching number, or None."""
    m = ((e.get("b") or {}).get(book) or {}).get(mk)
    if not m:
        return None
    d = {}
    for o in m.get("o") or []:
        if o[1] is not None and o[2] and o[0] not in d:
            d[o[0]] = (float(o[1]), float(o[2]))
    if len(d) != 2:
        return None
    (a, x), (b, y) = d.items()
    if (mk == "totals" and x[0] != y[0]) or (mk == "spreads" and abs(x[0] + y[0]) > 1e-9):
        return None
    return d


def fair(ln, side):
    o = [k for k in ln if k != side][0]
    a, b = 1 / ln[side][1], 1 / ln[o][1]
    return a / (a + b)


def load(cl, bk, sport, tag, d0, d1):
    ev = {}
    day = d0
    while day <= d1:
        try:
            d = json.loads(gzip.decompress(cl.get_object(Bucket=bk, Key=f"research/oddsapi/v1/{sport}/{tag}/g10/{day.isoformat()}.json.gz")["Body"].read()))
            for s in d.get("snaps") or []:
                t = T(s.get("ts") or s["req"])
                for e in s.get("ev") or []:
                    x = ev.setdefault(e["id"], {"h": e["h"], "a": e["a"], "st": e["st"], "s": {}})
                    x["s"][t] = e
        except Exception:
            pass
        day += timedelta(days=1)
    return ev


def moved_to(base, now, mk):
    """The side the move went to, or None. base/now: Pinnacle {side: (point, dec)}."""
    if mk == "totals":
        p0, p1 = list(base.values())[0][0], list(now.values())[0][0]
        if abs(p1 - p0) >= 1:
            return "Over" if p1 > p0 else "Under"
    else:
        for s in now:
            if s in base and base[s][0] - now[s][0] >= 1:      # this side's number went down = it got stronger
                return s
    same = all(s in base and abs(base[s][0] - now[s][0]) < 1e-9 for s in now)
    if same:
        for s in now:
            if fair(now, s) - fair(base, s) >= 0.02:
                return s
    return None


def grade(x, lg, mk, side, point):
    if mk == "totals":
        return finals.result({"league": lg, "game": f"{x['a']} vs {x['h']}", "start": x["st"], "type": "totals",
                              "side": side, "line": point})
    s1 = "1" if side == x["a"] else "2"
    return finals.result({"league": lg, "game": f"{x['a']} vs {x['h']}", "start": x["st"], "type": "spreads",
                          "side": s1, "line": point if s1 == "1" else -point})


def event_bet(x, mk, lg, min_gap_s=0):
    """The frozen #5 rule on one event -> (bet row or None, outcome). Shared by the research run and the forward paper
    tracker (pin_early_forward.py, Dec 16) so the two can never drift. min_gap_s: the bet snapshot must be at least this
    long after the trigger (the 10-minute stores need 0; minute data uses 600)."""
    start = T(x["st"])
    snaps = sorted((t, e) for t, e in x["s"].items() if t < start)
    pin = [(t, line(e, "pinnacle", mk), e) for t, e in snaps]
    pin = [q for q in pin if q[1]]
    early = [q for q in pin if (start - q[0]).total_seconds() > 24 * 3600]
    if len(early) < 2:
        return None, "no_early"
    base = early[0][1]
    for t, now, e in early[1:]:
        side = moved_to(base, now, mk)
        if not side:
            continue
        nxt = [q for q in pin if (q[0] - t).total_seconds() > max(0, min_gap_s - 1) and q[0] > t]
        if not nxt:
            return None, "no_next"
        tb, pn, eb = nxt[0]
        if side not in pn:
            return None, "no_next"
        pt = pn[side][0]
        best = None
        for b in RETAIL:
            q = line(eb, b, mk)
            d_ = after_fee(q[side][1], b) if q and side in q else None
            if q and side in q and abs(q[side][0] - pt) < 1e-9 and d_ and d_ > 1.01:
                if best is None or d_ > best[1]:
                    best = (b, d_)
        if not best:
            return None, "no_book"
        close = pin[-1][1]
        cf = fair(close, side) if side in close and abs(close[side][0] - pt) < 1e-9 else None
        return ({"t": tb, "dec": best[1], "book": best[0], "res": grade(x, lg, mk, side, pt),
                 "clv": (best[1] * cf - 1) if cf else None, "game": f"{x['a']} vs {x['h']}", "side": side,
                 "pt": pt, "lead_h": (start - tb).total_seconds() / 3600, "trig_t": t, "start": start}, "bet")
    return None, "no_trigger"


def card(rs, label):
    rs = sorted([r for r in rs if r["res"] in ("W", "L", "P")], key=lambda r: r["t"])
    if not rs:
        return f"   {label}: n 0"
    u = [(r["dec"] - 1) if r["res"] == "W" else (-1.0 if r["res"] == "L" else 0.0) for r in rs]
    n, h = len(u), len(u) // 2
    w, l, p = (sum(r["res"] == k for r in rs) for k in "WLP")
    roi = sum(u) / n
    random.seed(9)
    bs = sorted(sum(u[random.randrange(n)] for _ in range(n)) / n for _ in range(400))
    sd = (sum((b - sum(bs) / 400) ** 2 for b in bs) / 400) ** 0.5 or 1e-9
    pv = 0.5 * math.erfc((roi / sd) / math.sqrt(2))
    clv = [r["clv"] for r in rs if r.get("clv") is not None]
    wk = max(1.0, (rs[-1]["t"] - rs[0]["t"]).total_seconds() / 604800)
    books = {}
    for r in rs:
        books[r["book"]] = books.get(r["book"], 0) + 1
    return (f"   {label}: n {n} | {w}-{l}-{p} | units {sum(u):+.2f} | ROI {100 * roi:+.1f}% [95% {100 * bs[10]:+.1f}..{100 * bs[389]:+.1f}] "
            f"p {pv:.2g} | halves {100 * sum(u[:h]) / max(1, h):+.1f}%/{100 * sum(u[h:]) / max(1, n - h):+.1f}% | econCLV "
            f"{(100 * sum(clv) / len(clv)) if clv else float('nan'):+.2f}% (cov {len(clv)}/{n}) | {n / wk:.1f}/wk | books {books}")


def main():
    import boto3
    cl = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                      aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto")
    bk = os.environ["R2_BUCKET"]
    res = {}
    cache = {}
    for lab, sport, tag, d0, d1, per, mk, lg in STORES:
        ck = (sport, tag, d0)
        if ck not in cache:
            cache.clear()
            cache[ck] = load(cl, bk, sport, tag, d0, d1)
        ev = cache[ck]
        rows, trig, nobook = [], 0, 0
        for eid, x in ev.items():
            r, why = event_bet(x, mk, lg)
            trig += why in ("bet", "no_book", "no_next")
            nobook += why == "no_book"
            if r:
                rows.append(r)
        res.setdefault(lab, {})[per] = rows
        print(f"{lab} {per}: events {len(ev)}, triggers {trig}, no retail on the number {nobook}, bets {len(rows)}", flush=True)
    print("\n#5 PINNACLE EARLY MOVES (>24h before start) -> bet the moved-to side at the NEXT snapshot, best retail price")
    print(f"Holm bar {0.05 / len(res):.2g} (k={len(res)} markets). DISC -> VAL read once; EXPL = one period only.")
    am = lambda d: f"{(d - 1) * 100:+.0f}" if d >= 2 else f"{-100 / (d - 1):+.0f}"
    for per in ("DISC", "VAL"):
        print(f"\nNCAAB TOTALS {per} - every bet (executable after-fee price at the next snapshot):")
        for r in sorted(res.get("NCAAB totals", {}).get(per, []), key=lambda r: r["t"]):
            print(f"  {r['t']:%Y-%m-%d %H:%M}Z | {r['game'][:44]:44s} | {r['side']} {r['pt']} | {r['book']:11s} {am(r['dec'])} "
                  f"| lead {r['lead_h']:.0f}h | {r['res']} | CLV {'' if r['clv'] is None else f'{100 * r['clv']:+.1f}%'}")
    for lab, d in res.items():
        print(f" {lab}")
        for per in ("DISC", "VAL", "EXPL"):
            if per in d:
                print(card(d[per], per))


if __name__ == "__main__":
    main()

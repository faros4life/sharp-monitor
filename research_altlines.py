#!/usr/bin/env python3
"""HIGH-CONVICTION ALTERNATE LINES (Dec 14, 2026; research step 5, Peter: "Include high-conviction alternate spreads and
totals targeting 65-70% win rates"). Spreads and totals only.

PHASE=pull  one alternate-lines snapshot per game, ~120 min before start (event-level history; measured cost 20 credits
            per game for 2 markets), for the games already in the shared store. Download-once into R2:
            research/oddsapi/v1/<sport>/alts/<YYYY-MM-DD>/<event>.json.gz. Budget-gated exactly like oddsapi_hist.
PHASE=test  rules fixed before reading results (Dec 14):
  candidate  an alternate line at an executable book (Hard Rock, Novig, ProphetX) priced 1.35-1.60 decimal (-285..-167,
             i.e. a 62-74% favourite) - the "65-70% hit rate" zone
  fair       Pinnacle's no-vig probability at the EXACT same alternate line and side (both sides quoted by Pinnacle)
  bet        executable decimal >= (1 / fair) x 1.02  (a 2% edge over Pinnacle's fair); one bet per game + market (the
             biggest edge); graded on ESPN finals at that book's price, 1 unit risked
  report     win rate (expected ~65-70%), ROI with 95% interval, halves, plays/week, by league / market / book
Window 2024-11-15..2025-02-14; 2025-26 is the LOCKED holdout. Counts and units only.
"""
import gzip
import json
import math
import os
import statistics as st
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta

CASES = [("basketball_ncaab", "NCAAB", "totals+spreads"), ("basketball_nba", "NBA", "totals"),
         ("americanfootball_nfl", "NFL", "totals")]
FROM, TO = date.fromisoformat(os.environ.get("AL_FROM") or "2024-11-15"), date.fromisoformat(os.environ.get("AL_TO") or "2025-02-14")
GRID = os.environ.get("AL_GRID") or "g10"
EXEC = ("hardrockbet", "novig", "prophetx")
LEAD = timedelta(minutes=120)
LO, HI, EDGE = 1.35, 1.60, 1.02


def T(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def r2():
    import boto3
    return boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                        aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto"), os.environ["R2_BUCKET"]


def games(cl, bucket, sport, mtag):
    g = {}
    day = FROM
    while day <= TO:
        try:
            d = json.loads(gzip.decompress(cl.get_object(Bucket=bucket, Key=f"research/oddsapi/v1/{sport}/{mtag}/{GRID}/{day.isoformat()}.json.gz")["Body"].read()).decode())
            for s in d.get("snaps") or []:
                for e in s.get("ev") or []:
                    g.setdefault(e["id"], {"h": e["h"], "a": e["a"], "st": e["st"]})
        except Exception:
            pass
        day += timedelta(days=1)
    return {k: v for k, v in g.items() if FROM <= T(v["st"]).date() <= TO + timedelta(days=1)}


def pull():
    import oddsapi_hist as oh
    cl, bucket = r2()
    bud = oh.Budget()
    n = skipped = 0
    stop = ""
    for sport, lg, mtag in CASES:
        for eid, x in sorted(games(cl, bucket, sport, mtag).items(), key=lambda kv: kv[1]["st"]):
            st_ = T(x["st"])
            key = f"research/oddsapi/v1/{sport}/alts/{st_.date().isoformat()}/{eid}.json.gz"
            if oh.r2_has(cl, bucket, key):
                skipped += 1
                continue
            ok, why = bud.ok(20)
            if not ok:
                stop = why
                break
            ts = (st_ - LEAD).strftime("%Y-%m-%dT%H:%M:%SZ")
            q = urllib.parse.urlencode({"apiKey": os.environ["ODDS_API_KEY"], "date": ts, "bookmakers": "pinnacle,hardrockbet,novig,prophetx",
                                        "markets": "alternate_spreads,alternate_totals", "oddsFormat": "decimal"})
            try:
                with urllib.request.urlopen(f"{oh.API}/historical/sports/{sport}/events/{eid}/odds?{q}", timeout=60) as r:
                    bud.spent += int(float(r.headers.get("x-requests-last") or 0))
                    bud.remaining = int(float(r.headers.get("x-requests-remaining") or 0)) or bud.remaining
                    body = json.loads(r.read().decode())
            except urllib.error.HTTPError as e:
                if e.code in (404, 422):
                    oh.r2_put(cl, bucket, key, {"missing": e.code})
                    continue
                time.sleep(5)
                continue
            data = body.get("data") or {}
            oh.r2_put(cl, bucket, key, {"ts": body.get("timestamp"), "h": x["h"], "a": x["a"], "st": x["st"],
                                        "b": oh.compact([data])[0]["b"] if data else {}})
            n += 1
        if stop:
            break
    print(f"alts pull: {n} games stored, {skipped} already stored; credits {bud.spent}; remaining {bud.remaining}; "
          f"floor {bud.floor}; stop: {stop or 'finished'}")


def ladder(b, book, mk, home):
    """{(line, side_name): decimal} for one book's alternate market. spreads: line is that side's own point."""
    m = ((b or {}).get(book) or {}).get(mk) or {}
    return {(float(p), n): float(px) for n, p, px in m.get("o") or [] if p is not None and px}


def test():
    import finals
    cl, bucket = r2()
    allrows = []
    print(f"HIGH-CONVICTION ALT LINES | executable 1.35-1.60 dec at >= 2% over Pinnacle fair at the same alt line | "
          f"{FROM}..{TO} | holdout 2025-26 untouched")
    import collections
    for sport, lg, mtag in CASES:
        rows = []
        D = collections.Counter()
        edges = []
        for eid, x in games(cl, bucket, sport, mtag).items():
            st_ = T(x["st"])
            try:
                d = json.loads(gzip.decompress(cl.get_object(Bucket=bucket, Key=f"research/oddsapi/v1/{sport}/alts/{st_.date().isoformat()}/{eid}.json.gz")["Body"].read()).decode())
            except Exception:
                continue
            if d.get("missing"):
                D["missing"] += 1
                continue
            D["files"] += 1
            D["books:" + ",".join(sorted((d.get("b") or {}).keys()))[:60]] += 1
            for bkk, mm in (d.get("b") or {}).items():
                for mkk in mm:
                    D[f"mkt {bkk}.{mkk}"] += 1
            for mk, typ in (("alternate_totals", "totals"), ("alternate_spreads", "spreads")):
                pin = ladder(d.get("b"), "pinnacle", mk, x["h"])
                best = None
                for bk in EXEC:
                    for (L, side), dec in ladder(d.get("b"), bk, mk, x["h"]).items():
                        if not LO <= dec <= HI:
                            continue
                        D["cand in price band"] += 1
                        if (L, side) not in pin:
                            continue
                        D["pin has same line+side"] += 1
                        if typ == "totals":
                            other = ("Under" if side == "Over" else "Over", L)
                            ok = (L, other[0]) in pin
                            po = pin.get((L, other[0]))
                        else:
                            oth = x["a"] if side == x["h"] else x["h"]
                            po = pin.get((-L, oth))
                            ok = po is not None
                        if not ok:
                            continue
                        a, b = 1 / pin[(L, side)], 1 / po
                        fair = a / (a + b)
                        edge = dec * fair
                        D["priced vs fair"] += 1
                        edges.append(edge)
                        if edge >= EDGE and (best is None or edge > best["edge"]):
                            best = {"book": bk, "line": L, "side": side, "dec": dec, "fair": fair, "edge": edge, "typ": typ}
                if not best:
                    continue
                if typ == "totals":
                    res = finals.result({"league": lg, "game": f"{x['a']} vs {x['h']}", "start": x["st"], "type": "totals",
                                         "side": best["side"], "line": best["line"]})
                else:
                    side = "1" if best["side"] == x["a"] else "2"
                    p1line = best["line"] if side == "1" else -best["line"]
                    res = finals.result({"league": lg, "game": f"{x['a']} vs {x['h']}", "start": x["st"], "type": "spreads",
                                         "side": side, "line": p1line})
                rows.append(dict(best, eid=eid, t=st_, res=res, lg=lg))
        q = sorted(edges)
        print(f"  {lg} DIAG: {dict(D.most_common(14))}; edge p50 {q[len(q)//2] if q else None} p90 {q[int(.9*len(q))] if q else None} max {q[-1] if q else None}")
        for typ in ("totals", "spreads"):
            rs = [r for r in rows if r["typ"] == typ and r["res"] in ("W", "L", "P")]
            if rs:
                print(f"  {lg} {typ}: {summ(rs)}")
        allrows += [r for r in rows if r["res"] in ("W", "L", "P")]
    print(f"  ALL: {summ(allrows)}")
    for bk in EXEC:
        print(f"  at {bk}: {summ([r for r in allrows if r['book'] == bk])}")


def summ(rs):
    if not rs:
        return "n 0"
    u = [(r["dec"] - 1) if r["res"] == "W" else (-1.0 if r["res"] == "L" else 0.0) for r in rs]
    n, w, l = len(rs), sum(r["res"] == "W" for r in rs), sum(r["res"] == "L" for r in rs)
    roi = sum(u) / n
    se = st.pstdev(u) / math.sqrt(n) if n > 1 else float("nan")
    z = sorted(zip(rs, u), key=lambda q: q[0]["t"])
    hf = lambda q: 100 * sum(v for _, v in q) / len(q) if q else float("nan")
    wk = max(1.0, ((z[-1][0]["t"] - z[0][0]["t"]).days + 1) / 7)
    exp = 100 * st.mean(r["fair"] for r in rs)
    return (f"n {n} {w}-{l} win {100 * w / max(1, w + l):.1f}% (Pinnacle fair said {exp:.1f}%) units {sum(u):+.2f} ROI "
            f"{100 * roi:+.1f}% [95% {100 * (roi - 1.96 * se):+.1f}..{100 * (roi + 1.96 * se):+.1f}] halves "
            f"{hf(z[:n // 2]):+.1f}%/{hf(z[n // 2:]):+.1f}% | {n / wk:.1f}/wk")


if __name__ == "__main__":
    (pull if (os.environ.get("AL_PHASE") or "test") == "pull" else test)()

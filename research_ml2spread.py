#!/usr/bin/env python3
"""CBB MONEYLINE MONEY -> TAKE THE SPREAD (Dec 14, 2026; Peter: "if the money is on moneyline can we take spread",
"test spread"). The 12K idea applied to college basketball, on the Bets Board's graded NCAAB moneyline alerts.

Rules fixed before reading results (Dec 14):
  signal   a Bets Board NCAAB moneyline alert (team the money is on), Oct 23 - Dec 14 2026
  bet      that team's SPREAD at the first Odds API snapshot at/after the alert time, before tip:
             HR    Hard Rock's own line and price (where Peter bets)
             BEST  best executable price among Hard Rock / Novig / ProphetX / Kalshi at Pinnacle's main line
  cuts     reported, not chosen: all alerts; Kalshi small prints (size tercile from that book's earlier alerts);
           moneyline price band of the alert (-200 or shorter / -199..-101 / underdog)
  periods  Nov 16-30 and the Dec 1-14 window are shown separately (Dec 1-14 was the board study's locked check)
  grade    ESPN finals, 1 unit risked; econ CLV vs Pinnacle's last pre-game no-vig at the bet line
Data: R2 research/oddsapi/v1/basketball_ncaab/spreads/g10/ (downloaded once). Counts and units only.
"""
import gzip
import json
import math
import os
import statistics as st
from datetime import date, datetime, timedelta, timezone

import research_board_wf as W

EXEC = ("hardrockbet", "novig", "prophetx", "kalshi")


def T(s):
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def toks(s):
    import liquidity_monitor as lm
    return lm.toks(str(s or ""), "NCAAB")


def spreads(e, book):
    m = ((e.get("b") or {}).get(book) or {}).get("spreads")
    if not m:
        return None
    o = {x[0]: (float(x[1]), float(x[2])) for x in m.get("o") or [] if x[1] is not None and x[2]}
    return o if len(o) == 2 else None


def main():
    import boto3
    import finals
    cl = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                      aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto")
    bucket = os.environ["R2_BUCKET"]
    ev = {}
    day = date(2026, 10, 22)
    while day <= date(2026, 12, 14):
        try:
            d = json.loads(gzip.decompress(cl.get_object(Bucket=bucket, Key=f"research/oddsapi/v1/basketball_ncaab/spreads/g10/{day.isoformat()}.json.gz")["Body"].read()).decode())
            for s in d.get("snaps") or []:
                t = T(s.get("ts") or s["req"])
                for e in s.get("ev") or []:
                    x = ev.setdefault(e["id"], {"h": e["h"], "a": e["a"], "st": e["st"], "s": {}})
                    x["s"][t] = e
        except Exception:
            pass
        day += timedelta(days=1)
    idx = [(T(x["st"]), toks(x["h"]), toks(x["a"]), eid) for eid, x in ev.items()]
    rows = W.load()
    cuts_cache = {}
    out, miss = [], {"no game": 0, "no snapshot": 0, "no price": 0}
    for r in rows:
        if r["_lg"] != "NCAAB" or r["_mk"] != "moneyline":
            continue
        st_ = T(r.get("start_utc") or r["alerted_utc"])
        side = toks(r.get("side"))
        others = [t for t in (r.get("teams") or []) if t != r.get("side")]
        opp = toks(others[0]) if others else set()
        hit = [i for i in idx if abs((i[0] - st_).total_seconds()) <= 3 * 3600 and
               ((side & i[1] and opp & i[2]) or (side & i[2] and opp & i[1]))]
        if len(hit) != 1:
            miss["no game"] += 1
            continue
        x = ev[hit[0][3]]
        team = x["h"] if side & hit[0][1] else x["a"]
        start = T(x["st"])
        snaps = sorted((t, e) for t, e in x["s"].items() if r["_t"] <= t < start)
        if not snaps:
            miss["no snapshot"] += 1
            continue
        t, e = snaps[0]
        pin = spreads(e, "pinnacle")
        bets = {}
        hr = spreads(e, "hardrockbet")
        if hr and team in hr:
            bets["HR"] = (hr[team][0], hr[team][1], "hardrockbet")
        if pin and team in pin:
            L = pin[team][0]
            best = None
            for bk in EXEC:
                q = spreads(e, bk)
                if q and team in q and q[team][0] == L and (best is None or q[team][1] > best[1]):
                    best = (L, q[team][1], bk)
            if best:
                bets["BEST"] = best
        if not bets:
            miss["no price"] += 1
            continue
        close = next((spreads(e2, "pinnacle") for _, e2 in sorted(x["s"].items(), reverse=True)
                      if _ < start and spreads(e2, "pinnacle")), None)
        wk = r["_t"].replace(hour=0, minute=0, second=0, microsecond=0)
        if wk not in cuts_cache:
            cuts_cache[wk] = W.cuts_before(rows, wk)
        for v, (L, dec, bk) in bets.items():
            sidx = "1" if team == x["a"] else "2"
            p1 = L if sidx == "1" else -L
            res = finals.result({"league": "NCAAB", "game": f"{x['a']} vs {x['h']}", "start": x["st"], "type": "spreads",
                                 "side": sidx, "line": p1})
            cp = None
            if close and team in close and close[team][0] == L:
                o = [1 / close[k][1] for k in close]
                cp = (1 / close[team][1]) / sum(o)
            pa = W.num(r.get("price_american"))
            out.append({"v": v, "t": r["_t"], "eid": hit[0][3], "dec": dec, "book": bk, "res": res, "close_p": cp,
                        "band": W.band(r, cuts_cache[wk]), "kal": r.get("book") == "kalshi",
                        "mlb": None if pa is None else ("-200 or shorter" if pa <= -200 else ("-199..-101" if pa < 0 else "underdog"))})

    def S(rs):
        rs = [q for q in rs if q["res"] in ("W", "L", "P")]
        if not rs:
            return "n 0"
        rs.sort(key=lambda q: q["t"])
        u = [(q["dec"] - 1) if q["res"] == "W" else (-1.0 if q["res"] == "L" else 0.0) for q in rs]
        n, w, l = len(rs), sum(q["res"] == "W" for q in rs), sum(q["res"] == "L" for q in rs)
        roi = sum(u) / n
        se = st.pstdev(u) / math.sqrt(n) if n > 1 else float("nan")
        h = n // 2
        clv = [q["dec"] * q["close_p"] - 1 for q in rs if q["close_p"]]
        return (f"n {n} {w}-{l} win {100 * w / max(1, w + l):.1f}% units {sum(u):+.2f} ROI {100 * roi:+.1f}% "
                f"[95% {100 * (roi - 1.96 * se):+.1f}..{100 * (roi + 1.96 * se):+.1f}] halves {100 * sum(u[:h]) / max(1, h):+.1f}%/"
                f"{100 * sum(u[h:]) / max(1, n - h):+.1f}% | econ CLV {100 * st.mean(clv) if clv else float('nan'):+.2f}% ({len(clv)}/{n})")
    print(f"CBB MONEYLINE MONEY -> SPREAD | board NCAAB ML alerts Oct 23 - Dec 14 2026 | unmatched {miss}")
    for v in ("HR", "BEST"):
        s = [q for q in out if q["v"] == v]
        print(f"\n[{v}] {'Hard Rock line/price' if v == 'HR' else 'best exchange/HR at Pinnacle line'}")
        print(f"  all alerts             : {S(s)}")
        for b in ("-200 or shorter", "-199..-101", "underdog"):
            print(f"  ML {b:16s}   : {S([q for q in s if q['mlb'] == b])}")
        ks = [q for q in s if q["kal"] and q["band"] == "small"]
        print(f"  Kalshi small prints    : {S(ks)}")
        print(f"    excl. -200 or shorter: {S([q for q in ks if q['mlb'] != '-200 or shorter'])}")
        print(f"  Nov 16-30 / Dec 1-14   : {S([q for q in s if q['t'] < W.HOLD and q['t'] >= W.HOLD - timedelta(days=15)])}  ||  {S([q for q in s if q['t'] >= W.HOLD])}")


if __name__ == "__main__":
    main()

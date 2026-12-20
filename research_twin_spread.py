#!/usr/bin/env python3
"""TWIN MONEY 12-24h, moneyline signals played as the SAME TEAM'S SPREAD (Dec 20, 2026; Peter: "Yes play as spreads",
after "I dont want big moneyline favorites"). Research only, places nothing. Units and counts only.

Selection is exactly the live rule's replay: NFL pregame alerts >= $25K, as_index, completions, first TWIN per game,
first money on the side 12-24h before kickoff (twin_money.PUSH_LEAD_H).
Bet: for a moneyline TWIN, the team's Kalshi spread (KXNFLSPREAD) nearest even money AT THE TWIN TIME, priced from
the last Kalshi trade in the 6h before the TWIN (prefer a trade whose taker took our side = executable then),
plus Kalshi's taker fee. Graded by Kalshi's own market result. Spread/total TWINs keep their own alert price/result.
Limitation printed with the result: last-trade price, not the book's ask at that second.
"""
import collections
import json
import math
import statistics as st
import sys

import liquidity_monitor as lm
import twin_money as tw

SERIES = "KXNFLSPREAD"


def fee(p):
    return math.ceil(0.07 * p * (1 - p) * 100 - 1e-9) / 100


def am(p):
    return f"{-100 * p / (1 - p):.0f}" if p >= .5 else f"+{100 * (1 - p) / p:.0f}"


def selection():
    A = json.load(open("liquidity/alerts.json"))
    A = A if isinstance(A, list) else A.get("alerts", [])
    tw.LOOKBACK_S = 1e12
    R = []
    for a in A:
        if a.get("league") != "NFL" or a.get("artifact") or not a.get("teams") or a.get("side") is None \
                or not a.get("start_utc") or a["alerted_utc"] >= a["start_utc"] or (a.get("new_money") or 0) < 25e3:
            continue
        b = tw.as_index(a)
        if b:
            R.append(b)
    R.sort(key=lambda a: a["alerted_utc"])
    first = tw.first_per_game(tw.completions(R))
    lo, hi = tw.PUSH_LEAD_H
    return [c for c in first if lo <= (tw.ts(c["at"]["start_utc"]) - tw.ts(c["first_utc"])) / 3600 < hi]


def events():
    out = []
    for status in ("settled", "closed", "open"):
        try:
            out += lm.k_paged("/events", "events", {"series_ticker": SERIES, "status": status,
                                                    "with_nested_markets": "true", "limit": 200})
        except Exception as e:
            print("events", status, "unreadable:", type(e).__name__)
    return out


def trades(ticker, t0, t1):
    for path in ("/markets/trades", "/historical/trades"):
        try:
            x = lm.k_paged(path, "trades", {"ticker": ticker, "min_ts": int(t0), "max_ts": int(t1), "limit": 1000})
        except Exception:
            x = []
        if x:
            return x
    return []


def result(ticker, mk):
    r = (mk.get("result") or "").lower()
    if r in ("yes", "no"):
        return r
    for path in (f"/markets/{ticker}", f"/historical/markets/{ticker}"):
        try:
            r = ((lm.get(lm.KALSHI + path) or {}).get("market") or {}).get("result") or ""
        except Exception:
            r = ""
        if r.lower() in ("yes", "no"):
            return r.lower()
    return None


def tprice(x, side):
    for k in (f"{side}_price_dollars", f"{side}_price"):
        v = x.get(k)
        if v is not None:
            v = float(v)
            return v / 100 if v > 1 else v
    return None


def spread_bet(c, evs):
    a = c["rep"]
    teams = list(a["teams"])
    mine, other = teams[a["side"]], teams[1 - a["side"]]
    t1 = tw.ts(c["at"]["alerted_utc"])
    me = {"league": "NFL", "date": a.get("date"), "teams": teams}
    best = None
    for ev in evs:
        et = lm.split_teams(ev.get("title", ""))
        d = lm.k_event_date(ev.get("event_ticker", ""))
        if not et or not lm.same_game(me, {"league": "NFL", "date": d.isoformat() if d else None, "teams": list(et)}):
            continue
        for mk in ev.get("markets") or []:
            strike = lm.num(mk.get("floor_strike"))
            if strike is None:
                continue
            s = lm.team_side(mk.get("yes_sub_title") or mk.get("title") or "", [mine, other], "NFL")
            if s not in (0, 1):
                continue
            taker = "yes" if s == 0 else "no"
            tr = sorted(trades(mk["ticker"], t1 - 6 * 3600, t1), key=lambda x: str(x.get("created_time")))
            if not tr:
                continue
            pick = [x for x in tr if x.get("taker_side") == taker] or tr
            yp = tprice(pick[-1], "yes")
            if yp is None:
                continue
            p = yp if taker == "yes" else round(1 - yp, 4)
            if not 0.05 < p < 0.95:
                continue
            cand = {"ticker": mk["ticker"], "taker": taker, "line": -strike if s == 0 else strike, "price": p,
                    "pf": round(p + fee(p), 4), "mk": mk, "team": mine}
            if best is None or abs(p - .5) < abs(best["price"] - .5):
                best = cand
    if best:
        best["res"] = result(best["ticker"], best["mk"])
    return best


def units(pf, r):
    return (1 / pf - 1) if r == "W" else -1.0 if r == "L" else 0.0


def line(tag, xs):
    if not xs:
        print(f"{tag}: none")
        return
    w = sum(x > 0 for x in xs)
    l = sum(x < 0 for x in xs)
    se = st.stdev(xs) / math.sqrt(len(xs)) if len(xs) > 1 else 0
    print(f"{tag}: {len(xs)} bets {w}-{l} units {sum(xs):+.2f} ROI {100 * st.mean(xs):+.1f}% +/- {100 * se:.1f}")


def main():
    sel = selection()
    print("selected 12-24h first TWINs:", len(sel))
    evs = events()
    print("Kalshi spread events read:", len(evs))
    sp, ml_same, other, miss = [], [], [], 0
    band = collections.defaultdict(list)
    for c in sorted(sel, key=lambda c: c["at"]["start_utc"]):
        a = c["at"]
        p0, r0 = a.get("best_price"), a.get("result")
        if a.get("market") != "moneyline":
            if p0 and 0 < p0 < 1 and r0 in ("W", "L", "P"):
                other.append(units(p0, r0))
            continue
        b = spread_bet(c, evs)
        if not b or b["res"] not in ("yes", "no"):
            miss += 1
            print(a["date"], "|", c["rep"]["teams"][c["rep"]["side"]], "ML", am(p0) if p0 else "-", "| no Kalshi spread price/result")
            continue
        r = "W" if b["res"] == b["taker"] else "L"
        u = units(b["pf"], r)
        sp.append(u)
        if p0 and 0 < p0 < 1 and r0 in ("W", "L", "P"):
            ml_same.append(units(p0, r0))
        bk = "ML -300 or shorter" if p0 and p0 >= .75 else "ML -299 to -150" if p0 and p0 >= .6 else "ML -149 or longer"
        band[bk].append(u)
        print(a["date"], "|", b["team"], f"{b['line']:+g}", am(b["pf"]), "after fee | ML was", am(p0) if p0 else "-",
              r0 or "-", "| spread", r)
    print("---- RESULT (last-trade price + Kalshi fee, 1u flat)")
    line("ML signals played as spread", sp)
    line("same games at the moneyline", ml_same)
    line("spread/total TWINs (unchanged)", other)
    line("ALL 12-24h as played (spread + other)", sp + other)
    for k in ("ML -300 or shorter", "ML -299 to -150", "ML -149 or longer"):
        line("  spread, " + k, band[k])
    print("no Kalshi spread price/result:", miss)


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""PAPER LANE: NHL moneyline, ordinary money (Peter, Dec 15: "2 ok"). Nothing here places, pushes or sizes a bet.

Rule FIXED Dec 15 2026 14:30Z, before any forward play exists:
  - NHL moneyline money alert in the main liquidity feed; the FIRST alert per game-side, before the start
  - money NOT in NHL's own top third: the largest of Kalshi/Novig/ProphetX this-side depth is below the 2/3 rank of
    all EARLIER NHL moneyline first prints (needs >= 20 earlier prints) - causal, no look-ahead
  - price -150 or longer, underdogs included (Peter: "No large moneylines ... I don't mind moneylines especially dogs")
  - graded at the alert's own price, 1 unit, from the feed's own result field
  - forward record = alerts at/after FORWARD_FROM only; review at 50 graded plays; pass = ROI > 0 (Peter: ROI decides)
Why: Oct 22-Dec 14 scan, same rule: -150..-101 +9.6% n136, dogs +15.6% n64 (one of 24 scanned cells - a lead, not an edge).
Prints counts and units only."""
import executor as ex
import k12_signal as K

FORWARD_FROM = "2026-12-15T14:30:00Z"
BOOKS = ("kalshi", "novig", "prophetx")


def dec(a):
    a = float(a)
    return 1 + (a / 100 if a > 0 else 100 / -a)


def plays(rows=None):
    rows = rows if rows is not None else K.feed()
    xs = sorted([x for x in rows if str(x.get("league")).upper() == "NHL" and x.get("market") == "moneyline"
                 and x.get("price_american") is not None], key=lambda x: x["alerted_utc"])
    seen, hist, out = set(), [], []
    for x in xs:
        s0, at = ex.iso_t(x.get("start_utc")), ex.iso_t(x["alerted_utc"])
        if not s0 or s0 <= at:
            continue
        k = (tuple(sorted(x.get("teams") or [])), x.get("start_utc"), x.get("side"))
        if k in seen:
            continue
        seen.add(k)
        d = max(ex.k12_book_depth(x, b) for b in BOOKS)
        big = len(hist) >= 20 and d > 0 and sum(v <= d for v in hist) / len(hist) >= 2 / 3
        ok = len(hist) >= 20 and d > 0 and not big and float(x["price_american"]) >= -150
        if d > 0:
            hist.append(d)
        if ok:
            out.append(x)
    return out


def main():
    ps = plays()
    fwd = [x for x in ps if x["alerted_utc"] >= FORWARD_FROM]
    for lab, xs in (("history (rule-fitting window, not evidence)", [x for x in ps if x["alerted_utc"] < FORWARD_FROM]),
                    ("FORWARD PAPER", fwd)):
        g = [x for x in xs if x.get("result") in ("W", "L", "P")]
        u = [(dec(x["price_american"]) - 1) if x["result"] == "W" else (-1.0 if x["result"] == "L" else 0.0) for x in g]
        w, l = sum(x["result"] == "W" for x in g), sum(x["result"] == "L" for x in g)
        print(f"NHL ML ordinary money, -150 or longer | {lab}: {w}-{l} units {sum(u):+.2f} "
              f"ROI {100 * sum(u) / len(u) if u else 0:+.1f}% (graded {len(g)}, open {len(xs) - len(g)}; review at 50)")


if __name__ == "__main__":
    main()

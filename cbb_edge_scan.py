#!/usr/bin/env python3
"""CBB EDGE SCAN - does any way of reading the exchange money (the Bets Board data) win in college basketball?
(Peter, Dec 12 2:53 PM: "We need to find an edge cbb with bets board info.")

PRE-REGISTERED Dec 12, 2026, committed before this script was run on any outcome. Research only, paper only, no live
change, no paid data. Same method as edge_scan.py (Dec 12), applied to college basketball.

UNIVERSE: every graded NCAAB money alert in liquidity-extra/alerts.json (the money monitor's separate CBB record, Nov 2
onward; moneyline, spread, total), artifacts and close-suspect rows dropped, books not bettable dropped, pre-game only.
A rule is applied FIRST, then only the first qualifying alert per game and bet type is kept (first side only).

FEATURES (all known at the alert; nothing after it - no close, pull, CLV or result):
  every, band, ratio, size_x, new_x, surge, heavy, sharp, fav, steam, book, gap, fresh  - exactly as edge_scan.py
  plus four CBB features fixed in advance:
  top25  - a Top 25 team in the game: yes / no
  money  - new money at the alert: <$25k / $25-50k / $50k+
  price  - this side's price: heavy favourite (>= 0.75) / favourite (0.50-0.75) / underdog
  number - totals: under 140 / 140-145 / 145-155 / 155+ ; spreads: under 4.5 / 4.5-9.5 / 10+ ; moneylines: none
  off    - Peter's idea, Dec 12 2:54 PM ("CBB lines will be off, they can't be so perfect, too many games"): the alert's
           NUMBER against the median US sportsbook number for the same side at the alert, from the bettor's side
           (spread: alert line minus median; over: median minus line; under: line minus median):
           worse / same / better 0.5-1 / better 1.5+ ; spreads and totals only
Each feature bin is crossed with bet type (each of 3, and ALL).

TWO WAYS TO BET each cell, at prices quoted at the alert, after fees (edge_scan.cost): BACK the money's side at
best_price (Novig takers +0.03 p(1-p)); FADE the other side at fade_price on the trigger exchange. ROI per 1 unit risked.

SPLIT (chronological, fixed by alert COUNT, outcomes unseen): TRAIN = alerts before 2026-11-24 00:00 UTC; TEST after.
SELECTION (fixed, same as edge_scan): CANDIDATE = train n >= 30 and ROI >= +5%; PASS = test n >= 20 and ROI > 0.
LUCK BASELINE (fixed): 200 no-edge worlds drawn at each alert's own mid price; a cell counts only if its test units
beat the 95th percentile of the best passing cell in those worlds.

A cell that beats luck is a CANDIDATE only: next comes the Pinnacle check and Muse's verification, then Peter's call.
VERDICT on ROI only (Peter, Dec 9). Counts and units only."""
import json
import random
import statistics as st
import sys
from collections import Counter

import edge_scan as E

E.SPLIT = "2026-11-24"
E.LEAGUES = ("NCAAB",)
SRC = "liquidity-extra/alerts.json"


def load():
    import executor as ex
    src = {}
    for x in json.load(open(SRC))["alerts"]:
        if isinstance(x, dict):
            src[(x.get("key"), x.get("alerted_utc"))] = x
    out = []
    for x in src.values():
        if x.get("artifact") or x.get("close_suspect"):
            continue
        if str(x.get("book") or "").strip().lower() in ex.DOGS_NOT_BETTABLE:
            continue
        mk = x.get("market")
        if str(x.get("league") or "").upper() != "NCAAB" or mk not in E.MARKETS or x.get("result") not in ("W", "L"):
            continue
        if not x.get("alerted_utc") or not isinstance(x.get("lead_min"), (int, float)) or x["lead_min"] <= 0:
            continue
        bp = x.get("best_price")
        if not bp or not 0 < bp < 1:
            continue
        if x.get("best_price_book") == "novig":
            bp = bp + 0.03 * bp * (1 - bp)
        fp = E.cost(x.get("book"), x.get("fade_price")) if x.get("fade_price") else None
        bid = 1 - x["fade_price"] if x.get("fade_price") else None
        mid = (x["price"] + bid) / 2 if bid is not None and x.get("price") else x.get("price")
        d = x.get("depth_by_book") or {}
        books = [E.implied(v.get("price")) for b, v in (x.get("prices_by_book") or {}).items()
                 if b not in E.EXCH and isinstance(v, dict) and (mk == "moneyline" or v.get("point") == x.get("line"))]
        books = [b for b in books if b]
        out.append({
            "t": x["alerted_utc"], "lg": "NCAAB", "mk": mk, "res": x["result"], "back": bp, "fade": fp, "mid": mid,
            "game": ("NCAAB", x.get("date"), tuple(sorted(x.get("teams") or [x.get("game")])), mk),
            "lead": x.get("lead_min"), "ratio": (d.get(x.get("book")) or {}).get("ratio"),
            "size_x": x.get("size_x"), "new_x": x.get("new_x"),
            "surge": len(x.get("surge_books") or []) if "surge_books" in x else None,
            "heavy": sum(1 for b, v in d.items() if b != x.get("book") and v.get("heavier_side")),
            "sharp": "agree" if x.get("sharp_agree") else ("oppose" if x.get("sharp_oppose") else "neither"),
            "fav": "favourite" if (x.get("price") or 0) >= 0.5 else "underdog",
            "steam": None if x.get("price_when_first_seen") is None else x["price"] - x["price_when_first_seen"],
            "book": x.get("book"), "gap": (x["best_price"] - st.median(books)) if books else None,
            "fresh": "yes" if x.get("second_book_fresh") else "no",
            "top25": "yes" if x.get("top25") else "no",
            "money": x.get("new_money"), "p": x.get("price"), "line": x.get("line"),
            "off": off_of(x, mk),
        })
    out.sort(key=lambda r: r["t"])
    return out


def off_of(x, mk):
    """Bettor's-side advantage of the alert number over the median US sportsbook number (spreads and totals)."""
    if mk not in ("spread", "total") or x.get("line") is None:
        return None
    pts = [v.get("point") for b, v in (x.get("prices_by_book") or {}).items()
           if b not in E.EXCH and isinstance(v, dict) and isinstance(v.get("point"), (int, float))]
    if not pts:
        return None
    med, ln = st.median(pts), float(x["line"])
    if mk == "spread":
        return ln - med
    return (med - ln) if str(x.get("side") or "").upper() == "OVER" else (ln - med)


def number(r):
    ln = r["line"]
    if ln is None or r["mk"] == "moneyline":
        return None
    a = abs(float(ln))
    if r["mk"] == "total":
        return "under 140" if a < 140 else "140-145" if a < 145 else "145-155" if a < 155 else "155+"
    return "under 4.5" if a < 4.5 else "4.5-9.5" if a < 10 else "10+"


def bins(rows):
    F, g = E.bins(rows)
    F["top25"] = lambda r: r["top25"]
    F["money"] = lambda r: None if r["money"] is None else ("<25k" if r["money"] < 25000 else "25-50k" if r["money"] < 50000 else "50k+")
    F["price"] = lambda r: None if r["p"] is None else ("heavy favourite" if r["p"] >= 0.75 else "favourite" if r["p"] >= 0.5 else "underdog")
    F["number"] = number
    F["off"] = lambda r: None if r["off"] is None else ("worse" if r["off"] < -0.25 else "same" if r["off"] < 0.25
                                                         else "better 0.5-1" if r["off"] < 1.25 else "better 1.5+")
    return F, g


def main():
    rows = load()
    F, g = bins(rows)
    C = E.cells(rows, F)
    win = [r["res"] == "W" for r in rows]
    print(f"CBB EDGE SCAN (pre-registered Dec 12): {len(rows)} graded alerts; train {sum(r['t'] < E.SPLIT for r in rows)}, "
          f"test {sum(r['t'] >= E.SPLIT for r in rows)}; cells {len(C)}; by bet type {dict(Counter(r['mk'] for r in rows))}")
    allc = {k: v for k, v in C.items() if k[0] == "every"}
    for k, idx in sorted(allc.items()):
        for way in ("back", "fade"):
            print(f"  BASELINE {way.upper():4s} {k[3]:9s} | {E.fmt(E.units(rows, idx, win, way))}")
    real = E.select(rows, C, win)
    passed = sorted([x for x in real if x[4]], key=lambda x: -sum(x[3]))
    rng = random.Random(20261212)
    null_pass, null_best = [], []
    for _ in range(E.SIMS):
        w2 = [rng.random() < (r["mid"] or 0.5) for r in rows]
        p = [x for x in E.select(rows, C, w2) if x[4]]
        null_pass.append(len(p))
        null_best.append(max((sum(x[3]) for x in p), default=0.0))
    q = lambda v, a: sorted(v)[int(a * (len(v) - 1))]
    luck_n, luck_u = q(null_pass, .95), q(null_best, .95)
    print(f"\nCANDIDATES: {len(real)} | PASS test: {len(passed)}")
    print(f"LUCK BASELINE ({E.SIMS} no-edge worlds): cells passing mean {st.mean(null_pass):.1f}, 95th pct {luck_n}; "
          f"best passing cell's test units 95th pct {luck_u:+.1f}u")
    print("\nPASSING CELLS, ranked by test units:")
    for k, way, ua, ub, _ in passed[:30]:
        f, v, lg, mk = k
        print(f"  {way.upper():4s} {mk:9s} {f}={v:16s} | TRAIN {E.fmt(ua)} | TEST {E.fmt(ub)} "
              f"{'BEATS LUCK' if sum(ub) > luck_u else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

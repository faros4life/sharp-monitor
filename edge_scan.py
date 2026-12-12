#!/usr/bin/env python3
"""EDGE SCAN - which way of reading the exchange money, if any, actually wins? (Peter, Dec 12 12:01 AM: "We need to
find the edge ... Many different ways to figure out an edge. Find the most effective and profitable one").

PRE-REGISTERED Dec 12, 2026, committed before this script was run on any outcome. Research only, paper only, no
live change, no paid data. Reads the stored money alerts (liquidity/alerts.json + archive), nothing else.

UNIVERSE: every graded money alert (NFL, NCAAF, NBA, NHL; moneyline, spread, total), artifacts and close-suspect rows
dropped, books not bettable dropped. A rule is applied FIRST, then only the first qualifying alert per game and bet
type is kept (first side only) - the way an executor would act. Pre-game only: alerts with no start time or with
the game already started (lead <= 0) are dropped.

FEATURES (all known at the alert; nothing after it - no close, pull, CLV or result):
  every     - all alerts (the baseline)
  band      - lead time: under 4h / 4-12h / 12-24h / 24-48h / 48h+
  ratio     - trigger book, this side / other side at the top levels: <1.5 / 1.5-3 / 3+
  size_x    - trigger book, this-side size vs its own normal for the league and bet type: <2 / 2-4 / 4+
  new_x     - new money vs normal: <0.5 / 0.5-1.5 / 1.5+
  surge     - number of exchanges at 2x their normal size: 0 / 1 / 2+
  heavy     - number of other exchanges where this side is also the heavier side: 0 / 1 / 2+
  sharp     - sharp-monitor (Pinnacle move) on the same side / the other side / neither
  fav       - this side favourite (price >= 0.50) / underdog
  steam     - price at the alert minus price when the money first showed: up >= 2c / down >= 2c / flat
  book      - trigger exchange: kalshi / novig / polymarket / prophetx
  gap       - best after-fee exchange cost minus the median US sportsbook implied price for the same side and line;
              split at the TRAIN tertiles (cheap / middle / dear vs the books)
  fresh     - a second exchange has fresh money on the same side: yes / no
Each feature bin is crossed with league (each of 4, and ALL) and bet type (each of 3, and ALL).

TWO WAYS TO BET each cell, graded at prices that were quoted at the alert, after fees:
  BACK - the money's side at best_price (cheapest after-fee cost across exchanges at the alert); Novig takers charged
         the measured 0.03 x p(1-p) on top (Peter, Dec 11: Novig fee counts in research)
  FADE - the other side at fade_price on the trigger exchange (1 - best bid), after that exchange's taker fee
ROI per 1 unit risked. Pushes and ungraded rows dropped.

SPLIT (chronological, fixed): TRAIN = alerts before 2026-11-20 00:00 UTC; TEST = 2026-11-20 onward.
SELECTION (fixed): CANDIDATE = train n >= 30 and train ROI >= +5%. PASS = candidate with test n >= 20 and test
ROI > 0. Passing cells ranked by test units.

LUCK BASELINE (fixed): the whole selection is re-run 200 times on simulated outcomes drawn at each alert's own
no-fee market price (mid of the trigger book's bid and ask) - a world with no edge. Reported: how many cells pass by
luck (mean, 95th percentile) and the 95th percentile of the best passing cell's test units. A real cell counts only
if it beats that luck line. Anything that survives is a candidate for the Pinnacle check (does the side beat
Pinnacle's own number? does resting at fair beat taking?) and Muse's verification - never a live change by itself.

VERDICT on ROI only (Peter, Dec 9). Counts and units only in the log."""
import json
import math
import os
import random
import statistics as st
import sys
from collections import Counter, defaultdict

import last50_report as L

SPLIT = "2026-11-20"
LEAGUES = ("NFL", "NCAAF", "NBA", "NHL")
MARKETS = ("moneyline", "spread", "total")
EXCH = {"kalshi", "novig", "polymarket", "polymarket_us", "prophetx", "betopenly", "limitless"}
TAKER = {"kalshi": 0.07, "polymarket": 0.03, "novig": 0.03}
PX_FEE = 0.02
SIMS = int(os.environ.get("EDGE_SIMS") or 200)
MIN_TRAIN, MIN_TEST, MIN_ROI = 30, 20, 0.05


def cost(book, c):
    """After-fee cost of a $1 contract."""
    if c is None or not 0 < c < 1:
        return None
    if book == "prophetx":
        return 1 / (1 + (1 - PX_FEE) * (1 - c) / c)
    return c + TAKER.get(book, 0.0) * c * (1 - c)


def implied(am):
    try:
        am = float(am)
    except (TypeError, ValueError):
        return None
    return 100 / (am + 100) if am > 0 else -am / (-am + 100)


def load():
    import executor as ex
    rows = L.with_archive(json.load(open("liquidity/alerts.json"))["alerts"])
    out = []
    for x in rows:
        if not isinstance(x, dict) or x.get("artifact") or x.get("close_suspect"):
            continue
        if str(x.get("book") or "").strip().lower() in ex.DOGS_NOT_BETTABLE:
            continue
        lg, mk = str(x.get("league") or "").upper(), x.get("market")
        if lg not in LEAGUES or mk not in MARKETS or x.get("result") not in ("W", "L") or not x.get("alerted_utc"):
            continue
        if not isinstance(x.get("lead_min"), (int, float)) or x["lead_min"] <= 0:
            continue
        bp = x.get("best_price")
        if not bp or not 0 < bp < 1:
            continue
        if x.get("best_price_book") == "novig":          # alerts priced Novig at no fee; the measured 0.03 applies
            bp = bp + 0.03 * bp * (1 - bp)
        fp = cost(x.get("book"), x.get("fade_price")) if x.get("fade_price") else None
        bid = 1 - x["fade_price"] if x.get("fade_price") else None
        mid = (x["price"] + bid) / 2 if bid is not None and x.get("price") else x.get("price")
        d = x.get("depth_by_book") or {}
        books = [implied(v.get("price")) for b, v in (x.get("prices_by_book") or {}).items()
                 if b not in EXCH and isinstance(v, dict)
                 and (mk == "moneyline" or v.get("point") == x.get("line"))]
        books = [b for b in books if b]
        out.append({
            "t": x["alerted_utc"], "lg": lg, "mk": mk, "res": x["result"], "back": bp, "fade": fp, "mid": mid,
            "game": (lg, x.get("date"), tuple(sorted(x.get("teams") or [x.get("game")])), mk),
            "lead": x.get("lead_min"), "ratio": (d.get(x.get("book")) or {}).get("ratio"),
            "size_x": x.get("size_x"), "new_x": x.get("new_x"),
            "surge": len(x.get("surge_books") or []) if "surge_books" in x else None,
            "heavy": sum(1 for b, v in d.items() if b != x.get("book") and v.get("heavier_side")),
            "sharp": "agree" if x.get("sharp_agree") else ("oppose" if x.get("sharp_oppose") else "neither"),
            "fav": "favourite" if (x.get("price") or 0) >= 0.5 else "underdog",
            "steam": None if x.get("price_when_first_seen") is None else x["price"] - x["price_when_first_seen"],
            "book": x.get("book"), "gap": (x["best_price"] - st.median(books)) if books else None,
            "fresh": "yes" if x.get("second_book_fresh") else "no",
        })
    out.sort(key=lambda r: r["t"])
    return out


def bins(rows):
    tr = sorted(r["gap"] for r in rows if r["gap"] is not None and r["t"] < SPLIT)
    g1, g2 = tr[len(tr) // 3], tr[2 * len(tr) // 3]

    def cut(v, a, b, lab):
        return None if v is None else (lab[0] if v < a else lab[1] if v < b else lab[2])

    def band(m):
        if m is None:
            return None
        h = m / 60
        return "under 4h" if h < 4 else "4-12h" if h < 12 else "12-24h" if h < 24 else "24-48h" if h < 48 else "48h+"

    F = {
        "every": lambda r: "all",
        "band": lambda r: band(r["lead"]),
        "ratio": lambda r: cut(r["ratio"], 1.5, 3, ("<1.5", "1.5-3", "3+")),
        "size_x": lambda r: cut(r["size_x"], 2, 4, ("<2", "2-4", "4+")),
        "new_x": lambda r: cut(r["new_x"], 0.5, 1.5, ("<0.5", "0.5-1.5", "1.5+")),
        "surge": lambda r: None if r["surge"] is None else ("0", "1", "2+")[min(r["surge"], 2)],
        "heavy": lambda r: ("0", "1", "2+")[min(r["heavy"], 2)],
        "sharp": lambda r: r["sharp"],
        "fav": lambda r: r["fav"],
        "steam": lambda r: None if r["steam"] is None else ("up" if r["steam"] >= 0.02 else "down" if r["steam"] <= -0.02 else "flat"),
        "book": lambda r: r["book"],
        "gap": lambda r: cut(r["gap"], g1, g2, ("cheap vs books", "middle", "dear vs books")),
        "fresh": lambda r: r["fresh"],
    }
    return F, (g1, g2)


def cells(rows, F):
    """Cell -> list of row indices: rule first, then the first qualifying alert per game and bet type."""
    lab = {f: [fn(r) for r in rows] for f, fn in F.items()}
    out = {}
    for f in F:
        for v in sorted({x for x in lab[f] if x is not None}):
            for lg in LEAGUES + ("ALL",):
                for mk in MARKETS + ("ALL",):
                    seen, idx = set(), []
                    for i, r in enumerate(rows):
                        if lab[f][i] != v or (lg != "ALL" and r["lg"] != lg) or (mk != "ALL" and r["mk"] != mk):
                            continue
                        if r["game"] in seen:
                            continue
                        seen.add(r["game"])
                        idx.append(i)
                    if idx:
                        out[(f, v, lg, mk)] = idx
    return out


def units(rows, idx, win, way):
    us = []
    for i in idx:
        c = rows[i][way]
        if c is None or not 0 < c < 1:
            continue
        w = win[i] if way == "back" else not win[i]
        us.append((1 - c) / c if w else -1.0)
    return us


def select(rows, C, win):
    tr = [i for i, r in enumerate(rows) if r["t"] < SPLIT]
    trs = set(tr)
    res = []
    for k, idx in C.items():
        a = [i for i in idx if i in trs]
        b = [i for i in idx if i not in trs]
        for way in ("back", "fade"):
            ua, ub = units(rows, a, win, way), units(rows, b, win, way)
            if len(ua) < MIN_TRAIN or st.mean(ua) < MIN_ROI:
                continue
            res.append((k, way, ua, ub, len(ub) >= MIN_TEST and st.mean(ub) > 0))
    return res


def fmt(us):
    if not us:
        return "n   0"
    n, mu = len(us), st.mean(us)
    se = st.stdev(us) / math.sqrt(n) if n > 1 else float("nan")
    w = sum(u > 0 for u in us)
    return f"n {n:3d} {w}-{n - w} {sum(us):+6.1f}u ROI {100 * mu:+5.1f}% [{100 * (mu - 1.96 * se):+.0f},{100 * (mu + 1.96 * se):+.0f}]"


def main():
    rows = load()
    F, g = bins(rows)
    C = cells(rows, F)
    win = [r["res"] == "W" for r in rows]
    print(f"EDGE SCAN (pre-registered Dec 12): {len(rows)} graded alerts; train {sum(r['t'] < SPLIT for r in rows)}, "
          f"test {sum(r['t'] >= SPLIT for r in rows)}; cells {len(C)}; gap tertiles {g[0]:+.3f} / {g[1]:+.3f}")
    print("  by league:", dict(Counter(r["lg"] for r in rows)), "| by bet type:", dict(Counter(r["mk"] for r in rows)))

    real = select(rows, C, win)
    passed = sorted([x for x in real if x[4]], key=lambda x: -sum(x[3]))

    rng = random.Random(20261212)
    null_pass, null_best = [], []
    for s in range(SIMS):
        w2 = [rng.random() < (r["mid"] or 0.5) for r in rows]
        sel = select(rows, C, w2)
        p = [x for x in sel if x[4]]
        null_pass.append(len(p))
        null_best.append(max((sum(x[3]) for x in p), default=0.0))
    q = lambda v, a: sorted(v)[int(a * (len(v) - 1))]
    luck_n, luck_u = q(null_pass, .95), q(null_best, .95)
    print(f"\nCANDIDATES (train n>={MIN_TRAIN}, ROI>=+{int(MIN_ROI * 100)}%): {len(real)} | PASS test (n>={MIN_TEST}, ROI>0): "
          f"{len(passed)}")
    print(f"LUCK BASELINE ({SIMS} no-edge worlds): cells passing mean {st.mean(null_pass):.1f}, 95th pct {luck_n}; "
          f"best passing cell's test units 95th pct {luck_u:+.1f}u")
    print("\nPASSING CELLS, ranked by test units (BEATS LUCK = test units above the luck line):")
    for k, way, ua, ub, _ in passed[:40]:
        f, v, lg, mk = k
        tag = "BEATS LUCK" if sum(ub) > luck_u else ""
        print(f"  {way.upper():4s} {lg:5s} {mk:9s} {f}={v:16s} | TRAIN {fmt(ua)} | TEST {fmt(ub)} {tag}")

    # replication: for ALL-league passers, the same rule in each league over the whole period
    print("\nREPLICATION - ALL-league passing cells, the same rule league by league (whole period):")
    for k, way, ua, ub, _ in passed[:40]:
        f, v, lg, mk = k
        if lg != "ALL":
            continue
        parts = []
        for l2 in LEAGUES:
            idx = C.get((f, v, l2, mk))
            us = units(rows, idx or [], win, way)
            parts.append(f"{l2} {100 * st.mean(us):+.0f}% n{len(us)}" if us else f"{l2} -")
        print(f"  {way.upper():4s} {mk:9s} {f}={v:16s} | " + " | ".join(parts))


if __name__ == "__main__":
    sys.exit(main())

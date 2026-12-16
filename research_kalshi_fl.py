#!/usr/bin/env python3
"""Pro-systems test #1 (registration research/REGISTRATION_2026-12-15_pro_systems.md): Kalshi favorite-longshot bias and
maker vs taker returns, by league x market family x 5c taker-price band. 0 Odds API credits.

Data: the money-research Kalshi collection (research/kalshi_season, 15-min taker buckets). PRE-GAME buckets only (bucket
end <= true game start from the Odds API events index; tennis uses the labelled expiry-8h cutoff).
APPROXIMATION (stated in the report): every trade in a 15-min bucket is priced at that bucket's LAST trade price. Pre-game
prices are stable inside 15 min, but this can be off by about half the bid/ask (~1c) - a cell whose edge is under ~1.5c a
contract is flagged as needing an exact per-trade re-pull before it can be believed.

Taker pays 0.07*p*(1-p) per contract, maker 0.0175*p*(1-p). Taker return = PnL / (price + fee); maker holds the other
side at 1 - price. Edge cell (registered): return > 0 in discovery AND both discovery halves > 0; then 2026 validation
read once. p-values: one-sided, event-clustered bootstrap; Holm across every cell computed. Counts and percentages only.
"""
import math
import random
from collections import defaultdict
from datetime import datetime, timezone

import research_money as RM

TAKER, MAKER = 0.07, 0.0175
BAND = 0.05


def fam(kind):
    return "ML" if kind == "moneyline" else "SPTOT"


def legs(m, start):
    """-> [(t, taker_price, contracts, taker_won)] for pre-game buckets of one settled market."""
    res = m.get("result")
    if res not in ("yes", "no") or not start:
        return []
    out = []
    for k, ydol, ndol, p, n in m.get("b") or []:
        if p is None or not (0.01 < p < 0.99) or k + RM.BUCKET > start:
            continue
        if ydol:
            out.append((k, p, ydol / p, res == "yes"))
        if ndol:
            out.append((k, 1 - p, ndol / (1 - p), res == "no"))
    return out


def pnl(price, c, won, role):
    if role == "taker":
        g = (1 - price) if won else -price
        return c * (g - TAKER * price * (1 - price)), c * (price + TAKER * price * (1 - price))
    q = 1 - price                                   # maker holds the other side
    g = -((1 - price) if won else -price)
    return c * (g - MAKER * q * (1 - q)), c * (q + MAKER * q * (1 - q))


def stats(rows, role):
    """rows: [(t, event, price, c, won)] -> dict with ROI, win rate vs implied, halves, event-clustered p."""
    if not rows:
        return None
    rows = sorted(rows)
    byev = defaultdict(lambda: [0.0, 0.0])
    tot_p = tot_c = con = wins = imp = 0.0
    for t, ev, price, c, won in rows:
        p_, cost = pnl(price, c, won, role)
        byev[ev][0] += p_
        byev[ev][1] += cost
        tot_p += p_
        tot_c += cost
        con += c
        wins += c * won
        imp += c * price
    h = len(rows) // 2

    def roi(rs):
        a = b = 0.0
        for t, ev, price, c, won in rs:
            x, y = pnl(price, c, won, role)
            a += x
            b += y
        return a / b if b else float("nan")
    evs = list(byev.values())
    random.seed(11)
    bs = []
    for _ in range(300):
        smp = [evs[random.randrange(len(evs))] for _ in evs]
        b_ = sum(x[1] for x in smp)
        bs.append(sum(x[0] for x in smp) / b_ if b_ else 0)
    sd = (sum((x - sum(bs) / len(bs)) ** 2 for x in bs) / len(bs)) ** 0.5 or 1e-9
    r = tot_p / tot_c
    return {"roi": r, "h1": roi(rows[:h]), "h2": roi(rows[h:]), "events": len(byev), "contracts": con,
            "win": wins / con, "implied": imp / con, "p": 0.5 * math.erfc((r / sd) / math.sqrt(2)),
            "edge_c": tot_p / con}


def main():
    cl, bk = RM.r2()
    ms = RM.load_markets(cl, bk)
    ev = RM.selections(ms, RM.load_starts(cl, bk))
    cells = defaultdict(list)       # (per, lg, fam, band) -> [(t, event, price, c, won)]
    used = defaultdict(set)
    for key, e in ev.items():
        per, lg = key[0], key[1]
        for m in e["mk"]:
            for t, price, c, won in legs(m, e.get("start")):
                band = min(int(price / BAND), int(1 / BAND) - 1)
                cells[(per, lg, fam(m["kind"]), band)].append((t, key[2], price, c, won))
                used[(per, lg)].add(key[2])
    print("COVERAGE (period, league): events with pre-game Kalshi trades")
    for k in sorted(used):
        print(f"  {k}: {len(used[k])}{'  (tennis: expiry-8h cutoff, labelled)' if k[1] == 'TENNIS' else ''}")
    print("NOTE: 15-min bucket last-price approximation; |edge| < 1.5c/contract needs an exact re-pull before belief.\n")

    # favorite-longshot curve (discovery, all leagues pooled per family): actual win rate vs price paid
    print("FAVORITE-LONGSHOT CURVE (discovery, taker side): price band | contracts | implied | actual | taker ROI | maker ROI")
    for f in ("ML", "SPTOT"):
        for band in range(int(1 / BAND)):
            rs = [r for (per, lg, ff, b), v in cells.items() if per == "DISC" and ff == f and b == band for r in v]
            s, sm = stats(rs, "taker"), stats(rs, "maker")
            if s and s["contracts"] >= 1000:
                print(f"  {f} {band * 5:>2}-{band * 5 + 5:<3}c | {s['contracts']:>12,.0f} | {100 * s['implied']:5.1f}% | "
                      f"{100 * s['win']:5.1f}% | {100 * s['roi']:+6.1f}% | {100 * sm['roi']:+6.1f}%")
    print()

    k_tests = sum(1 for k in cells if k[0] == "DISC") * 2
    frozen = []
    print(f"CELLS (league x family x band x role) computed: {k_tests}; Holm bar {0.05 / max(1, k_tests):.1g}")
    for k in sorted(cells):
        if k[0] != "DISC":
            continue
        for role in ("taker", "maker"):
            s = stats(cells[k], role)
            if not s or s["events"] < 40:
                continue
            if s["roi"] > 0 and s["h1"] > 0 and s["h2"] > 0:
                frozen.append((k, role, s))
    print(f"FROZEN at end of discovery (>=40 events, ROI > 0 and both halves > 0): {len(frozen)}\n")
    frozen.sort(key=lambda x: x[2]["p"])
    for (per, lg, f, band), role, s in frozen:
        v = stats(cells.get(("VAL", lg, f, band), []), role)
        flag = "  (under 1.5c: needs exact re-pull)" if abs(s["edge_c"]) < 0.015 else ""
        print(f"### {lg} {f} taker price {band * 5}-{band * 5 + 5}c, {role.upper()}{flag}")
        print(f"   DISCOVERY: events {s['events']} | contracts {s['contracts']:,.0f} | implied {100 * s['implied']:.1f}% actual "
              f"{100 * s['win']:.1f}% | ROI {100 * s['roi']:+.1f}% | halves {100 * s['h1']:+.1f}%/{100 * s['h2']:+.1f}% | "
              f"edge {100 * s['edge_c']:+.2f}c/contract | p {s['p']:.2g} (Holm bar {0.05 / max(1, k_tests):.1g})")
        if v:
            print(f"   VALIDATION 2026 (read once): events {v['events']} | contracts {v['contracts']:,.0f} | implied "
                  f"{100 * v['implied']:.1f}% actual {100 * v['win']:.1f}% | ROI {100 * v['roi']:+.1f}% | halves "
                  f"{100 * v['h1']:+.1f}%/{100 * v['h2']:+.1f}% | edge {100 * v['edge_c']:+.2f}c/contract | p {v['p']:.2g}")
        else:
            print("   VALIDATION 2026: no data")


if __name__ == "__main__":
    main()

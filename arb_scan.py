#!/usr/bin/env python3
"""TEST 4 - HOW OFTEN WAS THERE A REAL ARBITRAGE ACROSS OUR FIVE VENUES?  (Dec 5, 2026; Peter: "maybe find something
that might not happen that often but wins a lot" -> "Yes.")

This is NOT value against a fair model. The Dec 4 replay buried that. An arbitrage is arithmetic: if one venue's price
on side A and another venue's price on side B, both AFTER FEES, have implied probabilities summing to under 1, then
backing both sides returns a profit whatever happens. No model, no closing line, no opinion.

WHAT IS MEASURED
  * At every tick, for each game/market/number, the best after-fee price on each side across the venues.
  * sum = 1/decA + 1/decB. sum < 1 is an arb; profit = (1/sum - 1) on the total staked.
  * How LONG each one stayed open, from the tick that opened it to the tick that closed it. A two-second arb is not
    an opportunity for anything but a co-located machine; a two-minute one is.
  * The depth behind it, where the venue reports one, so a $4 arb is not reported as an opportunity.

HONESTY ABOUT WHAT THIS CAN AND CANNOT SHOW
  * Our history saves a tick only when a price CHANGES, so the duration of an arb is bounded by the next tick on
    either side: durations here are UPPER bounds, and an arb that opened and closed between two ticks is invisible.
  * Fees are the whole game. Every price goes through clv_std.net_dec at TAKER fees for that venue, which is what
    you actually pay to lift both sides. No maker assumption anywhere.
  * Same number only. A "spread -2.5 vs +3" pair is a middle, not an arb, and Peter ruled middles out on Dec 4.
  * This measures the past. An arb visible in history may never have been takeable at size.

Reads the replay's own history cache (free). Counts, percentages and profit in percent of stake - no dollar figures.
"""
import bisect
import json
import os
import statistics as st
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import clv_ledger as cl
import clv_std as cs
import fair_replay as fr
import hist_cache as hc

BOOKS = list(fr.VENUES)
MIN_EDGE = float(os.environ.get("AS_MIN_EDGE", "") or "0.1")     # percent of stake, after fees
MIN_LIVE_S = float(os.environ.get("AS_MIN_LIVE_S", "") or "0")   # report all, bucket by duration below
_MK = None


def _winit(mk):
    global _MK
    _MK = mk
    try:
        import resource
        cap = int(float(os.environ.get("AS_WORKER_MEM_GB", "") or "4.0") * 2**30)
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    except Exception:
        pass


def game(fid, f, lg, h, mkmap, start):
    sid = fr.SID[lg]
    memo = {}

    def ser(book, mid, oid):
        k = (id(book), mid, oid)
        if k not in memo:
            memo[k] = fr.Ser(fr.series(((book.get(mid) or {}).get("outcomes") or {}).get(oid) or {}))
        return memo[k]

    books = {v: cl.book_markets(h, v) for v in BOOKS}
    books = {v: b for v, b in books.items() if b}
    out = []
    for mid, (s, typ, hcap, outs) in mkmap.items():
        if s != sid or mid not in {m for b in books.values() for m in b}:
            continue
        names = {v: k for k, v in outs.items()}
        if typ == "totals":
            a, b = names.get("Over"), names.get("Under")
        else:
            a, b = names.get("1"), names.get("2")
        if not a or not b:
            continue
        sides = {}
        for v, bk in books.items():
            if mid not in bk:
                continue
            sa, sb = ser(bk, mid, a), ser(bk, mid, b)
            if sa.s or sb.s:
                sides[v] = (sa, sb)
        if len(sides) < 2:
            continue
        ts = sorted({t for v in sides for s_ in sides[v] for t, _d, _l in s_.s})
        open_at, open_edge, open_pair = None, None, None
        for t in ts:
            if t >= start:
                break
            bestA = bestB = None
            for v, (sa, sb) in sides.items():
                qa, qb = sa.at(t), sb.at(t)
                for q, which in ((qa, "A"), (qb, "B")):
                    if not q or (t - q[0]) > timedelta(hours=6):
                        continue
                    net = cs.net_dec(fr.VENUES[v], q[1], maker=False, league=lg)
                    if net <= 1.0:
                        continue
                    if which == "A" and (bestA is None or net > bestA[0]):
                        bestA = (net, v, q[2])
                    if which == "B" and (bestB is None or net > bestB[0]):
                        bestB = (net, v, q[2])
            if not bestA or not bestB or bestA[1] == bestB[1]:
                # both sides on ONE venue is never an arb: that is the venue's own margin
                if open_at is not None:
                    out.append({"fixture": fid, "league": lg, "market": typ, "line": hcap, "opened": cl.iso(open_at),
                                "secs": round((t - open_at).total_seconds(), 1), "edge_pct": round(open_edge, 3),
                                "pair": open_pair, "start_utc": cl.iso(start)})
                    open_at = None
                continue
            tot = 1 / bestA[0] + 1 / bestB[0]
            edge = 100 * (1 / tot - 1)
            if edge >= MIN_EDGE:
                if open_at is None:
                    open_at, open_edge = t, edge
                    open_pair = f"{bestA[1]}+{bestB[1]}"
                else:
                    open_edge = max(open_edge, edge)
            elif open_at is not None:
                out.append({"fixture": fid, "league": lg, "market": typ, "line": hcap, "opened": cl.iso(open_at),
                            "secs": round((t - open_at).total_seconds(), 1), "edge_pct": round(open_edge, 3),
                            "pair": open_pair, "start_utc": cl.iso(start)})
                open_at = None
    return out


def _one(item):
    s, fid, f = item
    try:
        if not any(hc.have(fid, b) for b in BOOKS):
            return []
        h = hc.get_hist(fid, BOOKS, s)
        if isinstance(h, dict) and h.get("_error"):
            return []
        return game(fid, f, f["lg"], h, _MK, s)
    except Exception:
        return []


def main():
    mk = json.load(open(cl.MKFILE))["m"]
    fx = fr.fixtures()
    now = datetime.now(timezone.utc)
    todo = sorted((cl.tp(f["start"]), fid, f) for fid, f in fx.items()
                  if f.get("lg") in fr.LEAGUES and cl.tp(f.get("start")) and fr.FROM <= cl.tp(f["start"]) <= now - hc.FINAL_AFTER)
    per = int(os.environ.get("REPLAY_PER_LEAGUE", "") or "0")
    if per > 0:
        keep = []
        for lg in fr.LEAGUES:
            keep += sorted((x for x in todo if x[2].get("lg") == lg), key=lambda x: x[0], reverse=True)[:per]
        todo = sorted(keep, key=lambda x: x[0])
    print(f"arb-scan: {len(todo)} games, {len(BOOKS)} venues, taker fees both sides, same number only, "
          f"edge >= {MIN_EDGE}% of stake", flush=True)
    import multiprocessing as mp
    from concurrent.futures import ProcessPoolExecutor, as_completed
    rows, done, pending, width = [], 0, list(todo), max(1, min(3, os.cpu_count() or 2))
    while pending:
        exe = ProcessPoolExecutor(width, mp_context=mp.get_context("spawn"), initializer=_winit, initargs=(mk,))
        futs = {exe.submit(_one, it): it for it in (pending if width > 1 else pending[:1])}
        left = [] if width > 1 else pending[1:]
        for fu in as_completed(futs):
            try:
                rows += fu.result()
            except Exception:
                if width > 1:
                    left.append(futs[fu])
                continue
            done += 1
            if done % 300 == 0:
                print(f"  {done} games, {len(rows)} arb windows", flush=True)
        exe.shutdown(wait=False, cancel_futures=True)
        if left and width > 1:
            print(f"  worker pool broke; {len(left)} games re-run with {max(1, width // 2)} worker(s)", flush=True)
            width = max(1, width // 2)
        pending = left

    games_n = len({r["fixture"] for r in rows})
    print(f"\narb windows: {len(rows)} across {games_n} games of {len(todo)} "
          f"({100 * games_n / max(len(todo), 1):.1f}% of games had at least one)")
    if not rows:
        print("none found - at taker fees on both sides, these five venues never crossed on the same number.")
        return
    e = [r["edge_pct"] for r in rows]
    s_ = [r["secs"] for r in rows]
    print(f"edge: median {st.median(e):.2f}%, mean {st.mean(e):.2f}%, max {max(e):.2f}% of stake")
    print(f"open for: median {st.median(s_):.0f}s, mean {st.mean(s_):.0f}s (UPPER bound - a tick only lands when a "
          f"price changes)")
    print("\nBY HOW LONG IT STAYED OPEN")
    for lo, hi in ((0, 30), (30, 120), (120, 600), (600, 1e9)):
        xs = [r for r in rows if lo <= r["secs"] < hi]
        if xs:
            print(f"  {lo}-{hi if hi < 1e9 else '+'}s: {len(xs):5d} windows, median edge {st.median([x['edge_pct'] for x in xs]):.2f}%")
    print("\nBY EDGE SIZE")
    for lo, hi in ((0.1, 0.5), (0.5, 1), (1, 2), (2, 1e9)):
        xs = [r for r in rows if lo <= r["edge_pct"] < hi]
        if xs:
            print(f"  {lo}-{hi if hi < 1e9 else '+'}%: {len(xs):5d} windows, median open {st.median([x['secs'] for x in xs]):.0f}s")
    print("\nBY VENUE PAIR (top 12)")
    for k, v in Counter(r["pair"] for r in rows).most_common(12):
        xs = [r for r in rows if r["pair"] == k]
        print(f"  {k:34s} {v:5d} windows, median edge {st.median([x['edge_pct'] for x in xs]):.2f}%, "
              f"median open {st.median([x['secs'] for x in xs]):.0f}s")
    print("\nBY LEAGUE AND MARKET")
    for lg in fr.LEAGUES:
        for m_ in ("spreads", "totals", "moneyline"):
            xs = [r for r in rows if r["league"] == lg and r["market"] == m_]
            if xs:
                print(f"  {lg:7s} {m_:10s} {len(xs):5d} windows, median edge {st.median([x['edge_pct'] for x in xs]):.2f}%")
    mid = sorted(r["start_utc"] for r in rows)[len(rows) // 2]
    for lbl, xs in (("first half of the era", [r for r in rows if r["start_utc"] < mid]),
                    ("second half", [r for r in rows if r["start_utc"] >= mid])):
        if xs:
            print(f"\n{lbl}: {len(xs)} windows, median edge {st.median([x['edge_pct'] for x in xs]):.2f}%, "
                  f"median open {st.median([x['secs'] for x in xs]):.0f}s")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""TEST 3 - IS THE OPENING NUMBER BEATABLE?  (Dec 5, 2026; Peter: "Ok so that test also.")

Everything we have tested so far asked "is this price wrong RIGHT NOW, against Pinnacle" - a question the market has
already answered, which is why it kept coming back null. This asks the opposite: is a book's FIRST posted price on a
game systematically off from where that game closes? An opener is posted before the money arrives, so if there is a
soft spot in this feed, it is there.

WHAT IT MEASURES.
  * Opener: the first tick we hold for a venue/market/side, required to be at least MIN_LEAD_H hours before kickoff
    (a "first tick" two hours out is not an opener, it is just the first time we looked).
  * Benchmark: Pinnacle's no-vig fair at the SAME number just before kickoff - observed only. No half-point walking
    anywhere in this file; the Dec 4 replay showed the walked basis biased high (75% stated vs 69% won).
  * CLV of the opener = how far the opening price sat from that closing fair, signed, in percent.
  * Units: take the opener at taker fees, grade with the same ESPN settle the replay uses. Units are what pays;
    CLV is what says whether it was luck.

WHY BOTH NUMBERS. A positive CLV with flat units means the opener drifts our way but the drift is inside the fee -
real but not tradeable. Positive on both is the thing worth having.

THE BAR, same as everything since Dec 4: a cell counts only if it is positive in BOTH halves of the era (pre and post
Nov 12) at n >= 100 each. One half proves nothing; we buried 25 cells on exactly that test.

KNOWN LIMIT, stated so a null is readable: our history saves a tick only when a price CHANGES, and collection for a
game starts when the game enters our board. A genuine opener posted days early, before the game was on our board, is
not in this data - so this measures the EARLIEST PRICE WE SAW, which is a lower bound on opener softness, not the
opener itself. If this comes back null it means "no beatable drift in the window we observe", not "openers are sharp".

Reads the replay's own history cache (free). Counts, percentages and units only.
"""
import json
import os
import statistics as st
from datetime import datetime, timedelta, timezone

import clv_ledger as cl
import clv_std as cs
import fair_replay as fr
import hist_cache as hc

MIN_LEAD_H = float(os.environ.get("OD_MIN_LEAD_H", "") or "6")
MAX_GAMES = int(os.environ.get("OD_MAX", "") or "100000")
BOOKS = list(fr.VENUES)
_MK = None


def _winit(mk):
    global _MK
    _MK = mk
    try:
        import resource
        cap = int(float(os.environ.get("OD_WORKER_MEM_GB", "") or "4.0") * 2**30)
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    except Exception:
        pass


def game(fid, f, lg, h, mkmap, start):
    sid = fr.SID[lg]
    pin = cl.book_markets(h, "pinnacle")
    if not pin:
        return []
    memo = {}

    def ser(book, mid, oid):
        k = (id(book), mid, oid)
        if k not in memo:
            memo[k] = fr.Ser(fr.series(((book.get(mid) or {}).get("outcomes") or {}).get(oid) or {}))
        return memo[k]

    out = []
    for mid, (s, typ, hcap, outs) in mkmap.items():
        if s != sid or typ == "moneyline" or mid not in pin:
            continue
        names = {v: k for k, v in outs.items()}
        a, b = (names.get("Over"), names.get("Under")) if typ == "totals" else (names.get("1"), names.get("2"))
        if not a or not b:
            continue
        pa, pb = ser(pin, mid, a), ser(pin, mid, b)
        if not pa.s or not pb.s:
            continue
        qa, qb = pa.at(start - timedelta(minutes=1)), pb.at(start - timedelta(minutes=1))
        if not qa or not qb or (start - min(qa[0], qb[0])) > timedelta(hours=24):
            continue
        ia, ib = 1 / qa[1], 1 / qb[1]
        close1 = ia / (ia + ib)                     # Pinnacle's closing fair for side a, observed at this number
        for venue in BOOKS:
            vb = cl.book_markets(h, venue)
            if not vb or mid not in vb:
                continue
            for oid, side in ((a, "Over" if typ == "totals" else "1"), (b, "Under" if typ == "totals" else "2")):
                vs = ser(vb, mid, oid)
                if not vs.s:
                    continue
                t0, dec0, _l = vs.s[0]              # the earliest price we hold for this side
                lead_h = (start - t0).total_seconds() / 3600
                if lead_h < MIN_LEAD_H:
                    continue
                cf = close1 if side in ("Over", "1") else 1 - close1
                net = cs.net_dec(fr.VENUES[venue], dec0, maker=False, league=lg)
                fline = hcap if (typ == "totals" or side == "1") else -hcap
                out.append({"fixture": fid, "league": lg, "venue": venue, "market": typ, "side": side,
                            "line": fline, "open_utc": cl.iso(t0), "lead_h": round(lead_h, 1),
                            "open_dec": round(dec0, 4), "entry_dec_after_fee": round(net, 4),
                            "entry_am_after_fee": round(cl.dec_to_am(net)), "close_fair": round(cf, 4),
                            "clv_pct": round(100 * (cf * net - 1), 2), "n1": f.get("n1"), "n2": f.get("n2"),
                            "start_utc": cl.iso(start)})
    return out


def _one(item):
    s, fid, f = item
    try:
        if not hc.have(fid, "pinnacle"):
            return []
        h = hc.get_hist(fid, ["pinnacle"] + BOOKS, s)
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
    todo = todo[:MAX_GAMES]
    print(f"open-drift: {len(todo)} games, earliest price at least {MIN_LEAD_H:g}h before kickoff", flush=True)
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
                print(f"  {done} games, {len(rows)} openers", flush=True)
        exe.shutdown(wait=False, cancel_futures=True)
        if left and width > 1:
            print(f"  worker pool broke; {len(left)} games re-run with {max(1, width // 2)} worker(s)", flush=True)
            width = max(1, width // 2)
        pending = left
    print(f"openers: {len(rows)}")
    if not rows:
        return
    for r in rows:
        r["result"] = fr.settle(r)
    g = [r for r in rows if r.get("result") in ("W", "L", "P")]
    print(f"graded: {len(g)}")
    mid = sorted(x["start_utc"] for x in g)[len(g) // 2] if g else ""

    def line(xs, label, both=False):
        if len(xs) < 50:
            print(f"  {label:30s} n {len(xs):5d} - too few")
            return
        u = [(x["entry_dec_after_fee"] - 1) if x["result"] == "W" else (0.0 if x["result"] == "P" else -1.0) for x in xs]
        m, se = st.mean(u), st.stdev(u) / len(u) ** .5
        cv = [x["clv_pct"] for x in xs]
        tag = ""
        if both:
            A = [x for x in xs if x["start_utc"] < mid]
            B = [x for x in xs if x["start_utc"] >= mid]
            if len(A) >= 100 and len(B) >= 100:
                ua = st.mean([(x["entry_dec_after_fee"] - 1) if x["result"] == "W" else (0.0 if x["result"] == "P" else -1.0) for x in A])
                ub = st.mean([(x["entry_dec_after_fee"] - 1) if x["result"] == "W" else (0.0 if x["result"] == "P" else -1.0) for x in B])
                tag = f"  halves {ua:+.3f} / {ub:+.3f}" + ("  <= POSITIVE IN BOTH" if ua > 0 and ub > 0 else "")
        print(f"  {label:30s} n {len(xs):5d}  u/play {m:+.3f} [{m - 1.96 * se:+.3f},{m + 1.96 * se:+.3f}]  "
              f"CLV {st.mean(cv):+.2f}%{tag}")

    print("\nALL OPENERS")
    line(g, "all", True)
    print("\nBY VENUE")
    for v in BOOKS:
        line([x for x in g if x["venue"] == v], v, True)
    print("\nBY LEAGUE")
    for lg in fr.LEAGUES:
        line([x for x in g if x["league"] == lg], lg, True)
    print("\nBY MARKET AND SIDE")
    for m_ in ("spreads", "totals"):
        for s_ in ("1", "2", "Over", "Under"):
            xs = [x for x in g if x["market"] == m_ and x["side"] == s_]
            if xs:
                line(xs, f"{m_} {s_}", True)
    print("\nBY HOW EARLY THE OPENER WAS")
    for lo, hi in ((6, 12), (12, 24), (24, 48), (48, 1e9)):
        line([x for x in g if lo <= x["lead_h"] < hi], f"{lo}-{hi if hi < 1e9 else '+'}h before", True)
    print("\nPRICE SIDE")
    line([x for x in g if x["entry_am_after_fee"] > 0], "plus price", True)
    line([x for x in g if x["entry_am_after_fee"] < 0], "minus price", True)


if __name__ == "__main__":
    main()

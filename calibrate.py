#!/usr/bin/env python3
"""IS PINNACLE ACTUALLY THE SHARPEST CLOSE?  (Dec 5, 2026; Peter's queue item 1.)

Every conclusion this project has reached is denominated in ONE number: Pinnacle's no-vig closing price. The
fair-value kill, the de-vig fix, the respected-money labels, every CLV figure in every report. If that reference is
wrong in a league, every result is wrong in the same place and in the same direction - and a null would appear
exactly where an edge lives. Nobody has ever checked it.

THE TEST. For each game and each two-sided market at the closing minute, take every venue's own no-vig probability
on the same number, then score it against what actually happened:
    Brier     = mean (p - outcome)^2 . Lower is better. The standard proper score for probabilities.
    log loss  = mean -ln(p for the side that happened). Punishes confident errors harder.
Both are proper scores: a venue cannot improve them by shading its price, only by being right more often.

THE BLEND, AND THE TRAP IN IT. A simple average of venues usually beats any single book. But a blend whose weights
are chosen by looking at all the games is fitted to those games - the winner's curse that killed 25 cells on Dec 4.
So (Peter's own addition, Dec 5) weights are fitted on HALF the games and scored on the other half, and only the
holdout score is reported as the verdict.

READ IT THIS WAY. If Pinnacle wins everywhere, the ruler is sound and every past result stands. If a blend wins in
one league, only that league's figures need re-issuing. If Pinnacle LOSES badly somewhere, that is where to go
looking: our "fair" was wrong there, so an edge could have been hiding under a null the whole time.

Observed numbers only; a venue is scored on a market only where it quoted both sides of the SAME number Pinnacle
quoted, so every venue is graded on identical games. Reads the replay's history cache (free).
"""
import json
import os
import statistics as st
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import clv_ledger as cl
import fair_replay as fr
import hist_cache as hc

BOOKS = list(fr.VENUES)
_MK = None
_SHOUT = 3


def _winit(mk):
    global _MK
    _MK = mk
    try:
        import resource
        cap = int(float(os.environ.get("CB_WORKER_MEM_GB", "") or "4.0") * 2**30)
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    except Exception:
        pass


def game(fid, f, lg, h, mkmap, start):
    """[(league, market, line, {venue: p_side1}, side1_won)] at the closing minute."""
    sid = fr.SID[lg]
    memo, out = {}, []
    books = {v: b for v, b in ((v, cl.book_markets(h, v)) for v in BOOKS) if b}
    pin = cl.book_markets(h, "pinnacle")
    if not pin:
        return []
    books["pinnacle"] = pin
    at = start - timedelta(minutes=1)

    def ser(book, mid, oid):
        k = (id(book), mid, oid)
        if k not in memo:
            memo[k] = fr.Ser(fr.series(((book.get(mid) or {}).get("outcomes") or {}).get(oid) or {}))
        return memo[k]

    seen = {"markets": 0, "right_sport": 0, "two_sided": 0, "priced": 0, "settled": 0}
    for mid, (s, typ, hcap, outs) in mkmap.items():
        seen["markets"] += 1
        if s != sid or typ == "moneyline":
            continue
        seen["right_sport"] += 1
        names = {v: k for k, v in outs.items()}
        a, b = (names.get("Over"), names.get("Under")) if typ == "totals" else (names.get("1"), names.get("2"))
        if not a or not b:
            continue
        seen["two_sided"] += 1
        ps = {}
        for v, bk in books.items():
            if mid not in bk:
                continue
            qa, qb = ser(bk, mid, a).at(at), ser(bk, mid, b).at(at)
            if not qa or not qb or (at - min(qa[0], qb[0])) > timedelta(hours=6):
                continue
            ia, ib = 1 / qa[1], 1 / qb[1]
            ps[v] = ia / (ia + ib)
        if "pinnacle" not in ps or len(ps) < 2:
            continue
        seen["priced"] += 1
        side = "Over" if typ == "totals" else "1"
        line = hcap
        # settle() keys its memo on r["fixture"] - the first version of this file left that out, so every call
        # raised KeyError inside the worker's try and the run reported 0 scored markets. Suspect the reader first.
        row = {"fixture": fid, "league": lg, "market": typ, "line": line, "side": side,
               "n1": f.get("n1"), "n2": f.get("n2"), "start_utc": cl.iso(start), "entry_dec_after_fee": 2.0}
        res = fr.settle(row)
        if res not in ("W", "L"):
            continue
        seen["settled"] += 1
        out.append((lg, typ, ps, 1 if res == "W" else 0, cl.iso(start)))
    return out


def _one(item):
    s, fid, f = item
    try:
        if not hc.have(fid, "pinnacle"):
            return []
        h = hc.get_hist(fid, ["pinnacle"] + BOOKS, s)   # Dec 5: Pinnacle was never fetched - every game returned [] at "if not pin"
        if isinstance(h, dict) and h.get("_error"):
            return []
        return game(fid, f, f["lg"], h, _MK, s)
    except Exception as x:
        # Dec 5: this except swallowed every failure and the run reported "0 scored markets" twice. Say what broke.
        global _SHOUT
        if _SHOUT > 0:
            _SHOUT -= 1
            import traceback
            print(f"worker error on {fid}: {type(x).__name__}: {x}", flush=True)
            traceback.print_exc()
        return []


def brier(ps, ys):
    return st.mean((p - y) ** 2 for p, y in zip(ps, ys))


def logloss(ps, ys):
    import math
    e = 1e-6
    return st.mean(-math.log(max(min(p if y else 1 - p, 1 - e), e)) for p, y in zip(ps, ys))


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
    print(f"calibration: {len(todo)} games, closing no-vig price of every venue vs the result", flush=True)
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
                print(f"  {done} games, {len(rows)} scored markets", flush=True)
        exe.shutdown(wait=False, cancel_futures=True)
        if left and width > 1:
            width = max(1, width // 2)
        pending = left
    print(f"scored markets: {len(rows)}")
    if not rows:
        return
    starts = sorted(r[4] for r in rows)
    cut = starts[len(starts) // 2]

    def report(sel, title):
        xs = [r for r in rows if sel(r)]
        if len(xs) < 100:
            print(f"\n{title}: n {len(xs)} - too few")
            return
        print(f"\n{title}  (markets {len(xs)})")
        # every venue scored ONLY on markets where it and Pinnacle both quoted, so the comparison is like for like
        for v in BOOKS + ["pinnacle"]:
            have = [(r[2][v], r[3]) for r in xs if v in r[2]]
            if len(have) < 100:
                continue
            ps, ys = [h[0] for h in have], [h[1] for h in have]
            print(f"  {v:14s} n {len(have):6d}  Brier {brier(ps, ys):.4f}  logloss {logloss(ps, ys):.4f}")
        # blends: weights FITTED on the first half, SCORED on the second (Peter, Dec 5)
        A = [r for r in xs if r[4] < cut]
        B = [r for r in xs if r[4] >= cut]
        if len(A) < 100 or len(B) < 100:
            return
        cands = {"equal blend (all venues)": None}
        for v in BOOKS:
            cands[f"pinnacle+{v} 50/50"] = [v]
        best, bestsc = None, None
        for name, extra in cands.items():
            def mix(r):
                if extra is None:
                    vals = list(r[2].values())
                else:
                    vals = [r[2][k] for k in (["pinnacle"] + extra) if k in r[2]]
                return st.mean(vals) if vals else None
            a = [(mix(r), r[3]) for r in A if mix(r) is not None]
            if len(a) < 100:
                continue
            sc = brier([x[0] for x in a], [x[1] for x in a])
            if bestsc is None or sc < bestsc:
                best, bestsc = (name, extra), sc
        pb = [(r[2]["pinnacle"], r[3]) for r in B if "pinnacle" in r[2]]
        print(f"  -- fitted on the first half, scored on the second --")
        print(f"  pinnacle alone        n {len(pb):6d}  Brier {brier([x[0] for x in pb], [x[1] for x in pb]):.4f}")
        if best:
            name, extra = best
            def mix(r):
                vals = list(r[2].values()) if extra is None else [r[2][k] for k in (["pinnacle"] + extra) if k in r[2]]
                return st.mean(vals) if vals else None
            hb = [(mix(r), r[3]) for r in B if mix(r) is not None]
            if len(hb) >= 100:
                sb = brier([x[0] for x in hb], [x[1] for x in hb])
                pb2 = [(r[2]["pinnacle"], r[3]) for r in B if mix(r) is not None and "pinnacle" in r[2]]
                base = brier([x[0] for x in pb2], [x[1] for x in pb2])
                verdict = "BLEND WINS" if sb < base else "pinnacle holds"
                print(f"  best blend: {name:22s} n {len(hb):6d}  Brier {sb:.4f}  vs pinnacle {base:.4f}  -> {verdict}")

    report(lambda r: True, "ALL LEAGUES")
    for lg in fr.LEAGUES:
        report(lambda r, lg=lg: r[0] == lg, lg)
    for mkt in ("spreads", "totals"):
        report(lambda r, m=mkt: r[1] == m, f"market: {mkt}")


if __name__ == "__main__":
    main()

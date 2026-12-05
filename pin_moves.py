#!/usr/bin/env python3
"""PINNACLE MOVES: NEWS OR NOISE, AND WHO IS LAST TO CATCH UP.  (Dec 5, 2026; queue items 2 and 3.)

The lead-lag work established that the exchanges sit on the right side of Pinnacle's next move 56-61% of the time
and that Pinnacle does NOT lead them (reverse control 43-49%). That leaves two questions about the moves themselves.

ITEM 2 - NEWS LAG.  Some Pinnacle moves have money in front of them (an exchange already sat on the new side). Others
have nothing in front of them - the likeliest source is information: an injury, a scratch, weather. For each move
we ask how long every venue took to catch up (to close half of Pinnacle's move on the same number). If one venue is
consistently last after NO-LEAD moves, that venue is where a news move can still be bet after Pinnacle has priced it.

ITEM 3 - REVERSALS.  If Pinnacle moves and then gives half of it back inside the hour, the first move was noise.
Muse's framing, adopted: this is a CONDITIONER, not a lane. If led moves hold and unled moves reverse (or the other
way round), that tells the lead-following trades when NOT to follow.

DEFINITIONS, fixed before looking.
  * Move: Pinnacle's no-vig probability on one market/number changes by >= PIN_MIN points inside 30 minutes.
    Moves on the same market are kept at least 30 minutes apart (the first one wins), so one drift is one move.
  * Led: an exchange sat >= LEAD_PTS points on the move's side, read LEAD_S seconds before the move began.
  * Reversed: within REV_MIN minutes after the move ends, Pinnacle gives back >= half of it.
  * Caught up: a venue's own no-vig price has moved >= half of Pinnacle's move on the same number.
Observed numbers only; no half-point walking. Our ticks land only on a change, so catch-up times are upper bounds.
Reads the replay's history cache (free). Counts and minutes only.
"""
import bisect
import json
import os
import statistics as st
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import clv_ledger as cl
import fair_replay as fr
import hist_cache as hc
import lead_lag as ll

PIN_MIN = float(os.environ.get("PM_PIN_MIN", "") or "1.5")
LEAD_PTS = float(os.environ.get("PM_LEAD_PTS", "") or "0.5")
LEAD_S = float(os.environ.get("PM_LEAD_S", "") or "15")
REV_MIN = float(os.environ.get("PM_REV_MIN", "") or "60")
WIN = timedelta(minutes=30)
VEN = [v for v in fr.VENUES]
EXCH = [v for v in VEN if v != "hardrockbet"]
_MK = None


def _winit(mk):
    global _MK
    _MK = mk
    try:
        import resource
        cap = int(float(os.environ.get("PM_WORKER_MEM_GB", "") or "4.0") * 2**30)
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

    books = {v: cl.book_markets(h, v) for v in VEN}
    out = []
    for mid, (s, typ, hcap, outs) in mkmap.items():
        if s != sid or typ == "moneyline" or mid not in pin:
            continue
        pp = ll.nv_series(pin, mid, outs, typ, ser)
        if len(pp) < 2:
            continue
        ps, pt = ll.S(pp), [x[0] for x in pp]
        vs = {}
        for v, bk in books.items():
            if bk and mid in bk:
                sr = ll.nv_series(bk, mid, outs, typ, ser)
                if sr:
                    vs[v] = ll.S(sr)
        last_end = None
        for t, p in pp:
            if t >= start:
                break
            if last_end and t < last_end:
                continue
            j = bisect.bisect_left(pt, t + WIN)
            later = pp[j - 1] if j and pp[j - 1][0] > t else None
            if not later:
                continue
            d = later[1] - p
            if abs(d) < PIN_MIN:
                continue
            sg = 1 if d > 0 else -1
            last_end = later[0] + WIN
            led = False
            for v in EXCH:
                if v in vs:
                    q = vs[v].at(t - timedelta(seconds=LEAD_S))
                    if q is not None and (q - p) * sg >= LEAD_PTS:
                        led = True
                        break
            # reversal: the furthest Pinnacle gets back toward the start within REV_MIN after the move ends
            back = 0.0
            k = bisect.bisect_right(pt, later[0])
            while k < len(pp) and pp[k][0] <= later[0] + timedelta(minutes=REV_MIN) and pp[k][0] < start:
                back = max(back, (later[1] - pp[k][1]) * sg)
                k += 1
            rev = back >= abs(d) / 2
            # catch-up: minutes after the move ENDS until each venue has covered half of Pinnacle's move
            catch = {}
            for v, s_ in vs.items():
                v0 = s_.at(t)
                if v0 is None:
                    continue
                target = v0 + d / 2
                ix = bisect.bisect_right(s_.t, t)
                mins = None
                while ix < len(s_.p) and s_.p[ix][0] < start:
                    if (s_.p[ix][1] - target) * sg >= 0:
                        mins = max(0.0, (s_.p[ix][0] - later[0]).total_seconds() / 60)
                        break
                    ix += 1
                catch[v] = mins          # None = never caught up before the start
            out.append({"lg": lg, "typ": typ, "size": abs(d), "led": led, "rev": rev, "catch": catch,
                        "t": cl.iso(t), "lead_h": (start - t).total_seconds() / 3600})
    return out


def _one(item):
    s, fid, f = item
    try:
        if not hc.have(fid, "pinnacle"):
            return []
        h = hc.get_hist(fid, ["pinnacle"] + VEN, s)
        if isinstance(h, dict) and h.get("_error"):
            return []
        return game(fid, f, f["lg"], h, _MK, s)
    except Exception as x:
        print(f"worker error {fid}: {type(x).__name__}: {x}", flush=True)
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
    print(f"pin-moves: {len(todo)} games | move >= {PIN_MIN} pts in 30 min, one per drift | "
          f"led = exchange >= {LEAD_PTS} pts ahead {LEAD_S:g}s before | reversed = half given back within {REV_MIN:g} min",
          flush=True)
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
                print(f"  {done} games, {len(rows)} moves", flush=True)
        exe.shutdown(wait=False, cancel_futures=True)
        if left and width > 1:
            width = max(1, width // 2)
        pending = left
    print(f"Pinnacle moves (one per drift): {len(rows)}")
    if not rows:
        return
    mid = sorted(r["t"] for r in rows)[len(rows) // 2]

    def rrate(xs):
        return 100 * sum(1 for r in xs if r["rev"]) / len(xs) if xs else float("nan")

    print("\nITEM 3 - REVERSALS (share of moves that gave back half within the hour)")
    for lbl, sel in (("all", lambda r: True), ("LED by an exchange", lambda r: r["led"]),
                     ("NOT led (likely news)", lambda r: not r["led"])):
        xs = [r for r in rows if sel(r)]
        A = [r for r in xs if r["t"] < mid]
        B = [r for r in xs if r["t"] >= mid]
        print(f"  {lbl:26s} n {len(xs):6d}  reversed {rrate(xs):5.1f}%   halves {rrate(A):5.1f}% / {rrate(B):5.1f}%")
    for lg in fr.LEAGUES:
        xs = [r for r in rows if r["lg"] == lg]
        if len(xs) >= 100:
            print(f"  {lg:7s} led {rrate([r for r in xs if r['led']]):5.1f}%  not led {rrate([r for r in xs if not r['led']]):5.1f}%  (n {len(xs)})")
    for lo, hi in ((1.5, 3), (3, 5), (5, 1e9)):
        xs = [r for r in rows if lo <= r["size"] < hi]
        if xs:
            print(f"  move {lo}-{hi if hi < 1e9 else '+'} pts: n {len(xs):6d}  reversed {rrate(xs):5.1f}%  "
                  f"(led {rrate([r for r in xs if r['led']]):5.1f}% / not led {rrate([r for r in xs if not r['led']]):5.1f}%)")

    print("\nITEM 2 - NEWS LAG: minutes after Pinnacle's move until each venue covered half of it")
    for lbl, sel in (("NOT led (likely news)", lambda r: not r["led"]), ("LED by an exchange", lambda r: r["led"])):
        xs = [r for r in rows if sel(r)]
        print(f"  {lbl}  (moves {len(xs)})")
        for v in VEN:
            have = [r["catch"].get(v, "absent") for r in xs if v in r["catch"]]
            if len(have) < 100:
                continue
            caught = [m for m in have if m is not None]
            never = sum(1 for m in have if m is None)
            still5 = sum(1 for m in have if m is None or m > 5)
            print(f"    {v:14s} n {len(have):6d}  median {st.median(caught) if caught else float('nan'):6.1f} min  "
                  f"still behind at +5 min {100 * still5 / len(have):5.1f}%  never caught up before start {100 * never / len(have):5.1f}%")


if __name__ == "__main__":
    main()

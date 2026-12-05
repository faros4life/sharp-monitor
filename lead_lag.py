#!/usr/bin/env python3
"""TEST 1 - DOES ANY BOOK MOVE BEFORE PINNACLE?  (Dec 4, 2026; Peter: "think outside the box ... can you test 1 and 2")

The Dec 4 fair-value replay killed "this price is far from Pinnacle fair" as a trigger. The question that survives is
whether anyone LEADS Pinnacle: if a venue's own no-vig price on a market moves first and Pinnacle follows, then a slow
book (Hard Rock) can be bet in that direction BEFORE the move reaches it. That is HR1's mechanic, one step earlier.

WHAT IS MEASURED, and what is deliberately not.
  * Event: Pinnacle's no-vig probability on one market/line moves by >= PIN_MIN points within a 30-minute window.
  * For each venue, its OWN no-vig probability on the SAME market and the SAME number, LEAD_MIN minutes before that
    move. Lead = that venue already sat where Pinnacle was going.
  * Observed numbers only. Pinnacle must hang the venue's exact line; no half-point conversion anywhere in this file.
    The replay measured the walked basis as biased (75% stated vs 69% won), so a converted figure cannot answer this.
  * No fees. This is a question about INFORMATION, not about a tradeable price. A lead that exists only before fees is
    still a lead; whether it pays comes after, in the Hard Rock follow-through section.
  * Hard Rock follow-through: when a venue leads and Pinnacle then moves, was Hard Rock still at the old number
    FOLLOW_MIN minutes later? That, not the lead itself, is what a bot could have taken.

CONFOUND, STATED UP FRONT: two venues quoting the same market at the same time will correlate with Pinnacle's next move
by chance, because all three track the same information. The null is therefore not "no correlation" but "no MORE than
the reverse direction": the same statistic is computed with the roles swapped (Pinnacle leading the venue), and the
split-half test from the replay is applied to any cell that looks alive.

Reads only the replay's own history cache (free). Prints counts and rates; no money figures, no keys.
"""
import bisect
import collections
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import clv_ledger as cl
import fair_replay as fr
import hist_cache as hc
import tracker_build as tb

PIN_MIN = float(os.environ.get("LL_PIN_MIN", "") or "1.5")      # points of no-vig probability = a Pinnacle "move"
# Dec 4 (Peter: "10 min too long"): the lead is swept at SHORT offsets - a lead only matters if it is still there
# when a bot could act on it, and Hard Rock's own lag is measured in minutes.
LEADS_S = [float(x) for x in (os.environ.get("LL_LEADS") or "0.25,0.5,1,2,5").split(",")]
FOLLOWS_S = [float(x) for x in (os.environ.get("LL_FOLLOWS") or "0.25,0.5,1,2,5").split(",")]
WIN = timedelta(minutes=30)
MAX_GAMES = int(os.environ.get("LL_MAX", "") or "100000")
VENUES = [v for v in fr.VENUES if v != "hardrockbet"]
HR = "hardrockbet"


def nv_series(book, mid, outs, typ, fr_ser):
    """[(t, p_side1_novig)] for a two-sided market at one venue, no fees, no conversion."""
    names = {v: k for k, v in outs.items()}
    a, b = (names.get("Over"), names.get("Under")) if typ == "totals" else (names.get("1"), names.get("2"))
    if not a or not b:
        return []
    sa, sb = fr_ser(book, mid, a), fr_ser(book, mid, b)
    if not sa.s or not sb.s:
        return []
    out = []
    for t in sorted({x[0] for x in sa.s} | {x[0] for x in sb.s}):
        qa, qb = sa.at(t), sb.at(t)
        if not qa or not qb:
            continue
        if t - min(qa[0], qb[0]) > timedelta(hours=24):
            continue
        ia, ib = 1 / qa[1], 1 / qb[1]
        out.append((t, 100 * ia / (ia + ib)))
    return out


class S:
    def __init__(self, pts):
        self.p, self.t = pts, [x[0] for x in pts]

    def at(self, when):
        i = bisect.bisect_right(self.t, when) - 1
        return self.p[i][1] if i >= 0 else None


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

    books = {v: cl.book_markets(h, v) for v in VENUES + [HR]}
    rows = []
    for mid, (s, typ, hcap, outs) in mkmap.items():
        if s != sid or typ == "moneyline" or mid not in pin:
            continue
        pp = nv_series(pin, mid, outs, typ, ser)
        if len(pp) < 2:
            continue
        vs = {v: S(nv_series(b, mid, outs, typ, ser)) for v, b in books.items() if b and mid in b}
        vs = {v: s_ for v, s_ in vs.items() if s_.p}
        if not vs:
            continue
        ps = S(pp)
        for i, (t, p) in enumerate(pp):
            if t >= start:
                break
            j = bisect.bisect_left([x[0] for x in pp], t + WIN)
            later = pp[j - 1] if j and pp[j - 1][0] > t else None
            if not later:
                continue
            d = later[1] - p                      # Pinnacle's move, in probability points, over the window
            if abs(d) < PIN_MIN:
                continue
            row = {"fid": fid, "lg": lg, "typ": typ, "line": hcap, "t": t, "pin_move": d,
                   "pin_before": p, "pin_after": later[1]}
            for v, s_ in vs.items():
                if v == HR:
                    continue
                for L in LEADS_S:
                    q = s_.at(t - timedelta(seconds=round(60 * L)))
                    if q is not None:
                        row[f"{v}@{L:g}"] = q - p   # where the venue already was, vs Pinnacle then
            hrq = vs.get(HR)
            if hrq is not None:
                for F in FOLLOWS_S:
                    b = hrq.at(later[0] + timedelta(seconds=round(60 * F)))
                    if b is not None:
                        row[f"hr_after@{F:g}"] = b - later[1]
            rows.append(row)
    return rows


def _one(item):
    s, fid, f = item
    try:
        if not hc.have(fid, "pinnacle"):
            return []
        h = hc.get_hist(fid, ["pinnacle"] + VENUES + [HR], s)
        if isinstance(h, dict) and h.get("_error"):
            return []
        return game(fid, f, f["lg"], h, _MK, s)
    except Exception:
        return []


_MK = None


def _winit(mk):
    """Spawned worker: take the market map and a hard memory cap, so one heavy game cannot take the runner down."""
    global _MK
    _MK = mk
    try:
        import resource
        cap = int(float(os.environ.get("LL_WORKER_MEM_GB", "") or "4.0") * 2**30)
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
    except Exception:
        pass


def main():
    global _MK
    _MK = json.load(open(cl.MKFILE))["m"]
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
    print(f"lead-lag: {len(todo)} games, Pinnacle move >= {PIN_MIN} pts in {WIN.seconds // 60} min, "
          f"venue read {LEADS_S} min before", flush=True)
    # Dec 5: the first run died with NO LOG - the runner was lost, the same memory kill that took the replay's
    # compute down twice. Same remedy: spawned workers (they start small, so the cap means what it says), capped,
    # and a dead worker costs its games a retry instead of the whole run.
    import multiprocessing as mp
    from concurrent.futures import ProcessPoolExecutor, as_completed
    rows, done = [], 0
    pending, width = list(todo), max(1, min(3, os.cpu_count() or 2))
    while pending:
        exe = ProcessPoolExecutor(width, mp_context=mp.get_context("spawn"), initializer=_winit, initargs=(_MK,))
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
                print(f"  {done} games, {len(rows)} Pinnacle moves", flush=True)
        exe.shutdown(wait=False, cancel_futures=True)
        if left and width > 1:
            print(f"  worker pool broke; {len(left)} games re-run with {max(1, width // 2)} worker(s)", flush=True)
            width = max(1, width // 2)
        pending = left
    print(f"Pinnacle moves found: {len(rows)}")
    if not rows:
        return
    import statistics as st

    def report(sel, title, leads=None):
        print(f"\n{title}")
        for v in VENUES:
          for L in (leads or LEADS_S):
            k = f"{v}@{L:g}"
            xs = [(r[k], r["pin_move"]) for r in rows if k in r and sel(r)]
            v_ = f"{v} -{L:g}m"
            if len(xs) < 50:
                print(f"  {v_:20s} n {len(xs):5d} - too few")
                continue
            # LEAD SCORE: did the venue already sit on the side Pinnacle moved to? +1 right side, -1 wrong side.
            right = sum(1 for a, d in xs if (a > 0) == (d > 0))
            mean = st.mean(a * (1 if d > 0 else -1) for a, d in xs)
            se = st.stdev([a * (1 if d > 0 else -1) for a, d in xs]) / len(xs) ** .5
            print(f"  {v_:20s} n {len(xs):5d}  right side {100 * right / len(xs):5.1f}%  "
                  f"lead {mean:+.2f} pts [{mean - 1.96 * se:+.2f},{mean + 1.96 * se:+.2f}]")

    report(lambda r: True, "LEAD (venue's own price, N min before Pinnacle moved; 50% right side = no lead):")
    best = min(LEADS_S)
    for lg in fr.LEAGUES:
        report(lambda r, lg=lg: r["lg"] == lg, f"LEAD - {lg}:", leads=[best])
    mid = sorted(r["t"] for r in rows)[len(rows) // 2]
    report(lambda r: r["t"] < mid, "LEAD - first half of the era:")
    report(lambda r: r["t"] >= mid, "LEAD - second half:")

    print("\nHARD ROCK FOLLOW-THROUGH: after Pinnacle moved, was Hard Rock still behind N min later?")
    for F in FOLLOWS_S:
        k = f"hr_after@{F:g}"
        hr = [r for r in rows if k in r]
        if not hr:
            continue
        still = [r for r in hr if abs(r[k]) >= PIN_MIN and (r[k] > 0) == (r["pin_move"] < 0)]
        c = collections.Counter(r["lg"] for r in still)
        print(f"  +{F:g}m  n {len(hr):5d}  still behind >= {PIN_MIN} pts: {len(still)} "
              f"({100 * len(still) / len(hr):.1f}%)  [" + ", ".join(f"{a} {b}" for a, b in sorted(c.items())) + "]")


if __name__ == "__main__":
    main()

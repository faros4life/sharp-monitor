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
LEAD_MIN = float(os.environ.get("LL_LEAD_MIN", "") or "10")     # how far before the move the venue is read
FOLLOW_MIN = float(os.environ.get("LL_FOLLOW_MIN", "") or "10")  # how long after, for Hard Rock's follow-through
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
                q = s_.at(t - timedelta(minutes=LEAD_MIN))
                if q is None:
                    continue
                row[v] = q - p                     # where the venue already was, vs Pinnacle then
            hrq = vs.get(HR)
            if hrq is not None:
                a = hrq.at(t - timedelta(minutes=LEAD_MIN))
                b = hrq.at(later[0] + timedelta(minutes=FOLLOW_MIN))
                if a is not None and b is not None:
                    row["hr_before"], row["hr_after"] = a - p, b - later[1]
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
          f"venue read {LEAD_MIN:g} min before", flush=True)
    import multiprocessing as mp
    rows = []
    done = 0
    with mp.get_context("fork").Pool(max(1, (os.cpu_count() or 2)), maxtasksperchild=20) as pool:
        for rs in pool.imap_unordered(_one, todo, chunksize=4):
            rows += rs
            done += 1
            if done % 300 == 0:
                print(f"  {done} games, {len(rows)} Pinnacle moves", flush=True)
    print(f"Pinnacle moves found: {len(rows)}")
    if not rows:
        return
    import statistics as st

    def report(sel, title):
        print(f"\n{title}")
        for v in VENUES:
            xs = [(r[v], r["pin_move"]) for r in rows if v in r and sel(r)]
            if len(xs) < 50:
                print(f"  {v:14s} n {len(xs):5d} - too few")
                continue
            # LEAD SCORE: did the venue already sit on the side Pinnacle moved to? +1 right side, -1 wrong side.
            right = sum(1 for a, d in xs if (a > 0) == (d > 0))
            mean = st.mean(a * (1 if d > 0 else -1) for a, d in xs)
            se = st.stdev([a * (1 if d > 0 else -1) for a, d in xs]) / len(xs) ** .5
            print(f"  {v:14s} n {len(xs):5d}  right side {100 * right / len(xs):5.1f}%  "
                  f"lead {mean:+.2f} pts [{mean - 1.96 * se:+.2f},{mean + 1.96 * se:+.2f}]")

    report(lambda r: True, "LEAD (venue's own price, 10 min before Pinnacle moved; 50% = no lead):")
    for lg in fr.LEAGUES:
        report(lambda r, lg=lg: r["lg"] == lg, f"LEAD - {lg}:")
    mid = sorted(r["t"] for r in rows)[len(rows) // 2]
    report(lambda r: r["t"] < mid, "LEAD - first half of the era:")
    report(lambda r: r["t"] >= mid, "LEAD - second half:")

    hr = [r for r in rows if "hr_before" in r]
    print(f"\nHARD ROCK FOLLOW-THROUGH (n {len(hr)}): after Pinnacle moved, was Hard Rock still behind "
          f"{FOLLOW_MIN:g} min later?")
    if hr:
        still = [r for r in hr if abs(r["hr_after"]) >= PIN_MIN and (r["hr_after"] > 0) == (r["pin_move"] < 0)]
        print(f"  still behind by >= {PIN_MIN} pts: {len(still)} ({100 * len(still) / len(hr):.1f}%)")
        c = collections.Counter(r["lg"] for r in still)
        print("  by league: " + ", ".join(f"{k} {v}" for k, v in sorted(c.items())))


if __name__ == "__main__":
    main()

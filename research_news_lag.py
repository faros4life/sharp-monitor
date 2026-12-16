#!/usr/bin/env python3
"""Pro-systems test #3 (registration research/REGISTRATION_2026-12-15_pro_systems.md + amendment A3): news lag.
Run on the STORED 10-minute Odds API history first (0 credits); the registration's ~100K-credit download is only needed
if a finer grid is wanted.

Trigger (frozen): in the final 3h before start, between two consecutive Pinnacle snapshots, the main line moves >= 1 point
or, on the same number, one side's no-vig probability rises >= 3pp. First trigger per game and market.
At the trigger snapshot, every retail book (Hard Rock, Novig, ProphetX, Kalshi, Polymarket US) is checked:
  STALE-NUMBER: the book still offers the moved-to side on Pinnacle's OLD number (the better number) -> bet it there.
  STALE-PRICE : the book is on Pinnacle's NEW number with EV > 0 against Pinnacle's new no-vig -> bet it there.
Best eligible book per trigger. The quote is the book's state at the trigger snapshot (10-min grid: real latency to act
is ignored - stated). LAG: snapshots until each book's line or side probability moves at least half of Pinnacle's move.
Graded on ESPN finals; econ CLV vs Pinnacle's last pre-game no-vig on the bet number. Counts and units only.
"""
import os
from datetime import timedelta

import research_pin_early as P
from research_money import after_fee

RETAIL = P.RETAIL


def main():
    import boto3
    cl = boto3.client("s3", endpoint_url=os.environ["R2_ENDPOINT"], aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                      aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto")
    bk = os.environ["R2_BUCKET"]
    res, lags = {}, {}
    cache = {}
    for lab, sport, tag, d0, d1, per, mk, lg in P.STORES:
        ck = (sport, tag, d0)
        if ck not in cache:
            cache.clear()
            cache[ck] = P.load(cl, bk, sport, tag, d0, d1)
        ev = cache[ck]
        rows, trig = [], 0
        for eid, x in ev.items():
            start = P.T(x["st"])
            snaps = sorted((t, e) for t, e in x["s"].items() if t < start and (start - t) <= timedelta(hours=3))
            pin = [(t, P.line(e, "pinnacle", mk), e) for t, e in snaps]
            pin = [q for q in pin if q[1]]
            for i in range(1, len(pin)):
                t0, a, _ = pin[i - 1]
                t1, b, e1 = pin[i]
                if (t1 - t0) > timedelta(minutes=15):
                    continue
                side = P.moved_to(a, b, mk)
                if not side or side not in a or side not in b:
                    continue
                if mk != "totals" and abs(a[side][0] - b[side][0]) < 1e-9 and P.fair(b, side) - P.fair(a, side) < 0.03:
                    continue                      # same number: need a >= 3pp rise (moved_to uses 2pp)
                if mk == "totals" and a[side][0] == b[side][0] and P.fair(b, side) - P.fair(a, side) < 0.03:
                    continue
                trig += 1
                old_pt, new_pt, f_new = a[side][0], b[side][0], P.fair(b, side)
                better = (lambda p: p < old_pt - 1e-9) if (mk == "totals" and side == "Over") else (lambda p: p > old_pt + 1e-9)
                cands = []
                for bk_ in RETAIL:
                    q = P.line(e1, bk_, mk)
                    if not q or side not in q or q[side][1] <= 1.01:
                        continue
                    pt, dec = q[side][0], after_fee(q[side][1], bk_)
                    if not dec or dec <= 1.01:
                        continue
                    if abs(pt - old_pt) < 1e-9 and abs(old_pt - new_pt) > 1e-9:
                        cands.append(("STALE-NUMBER", bk_, pt, dec, None))
                    elif abs(pt - new_pt) < 1e-9 and dec * f_new - 1 > 0:
                        cands.append(("STALE-PRICE", bk_, pt, dec, dec * f_new - 1))
                    # lag: snapshots until this book moves half of Pinnacle's move
                    later = [(t, P.line(e, bk_, mk)) for t, e in snaps if t > t1]
                    q0 = P.line(dict(pin[i - 1][2]), bk_, mk)
                    n = None
                    for j, (t, ql) in enumerate(later, 1):
                        if not ql or side not in ql:
                            continue
                        moved = abs(ql[side][0] - (q0[side][0] if q0 and side in q0 else pt)) >= 0.5 * max(0.5, abs(new_pt - old_pt))
                        if moved:
                            n = j
                            break
                    lags.setdefault(bk_, []).append(n)
                if cands:
                    kind, bk_, pt, dec, edge = max(cands, key=lambda c: c[3])
                    close = pin[-1][1]
                    cf = P.fair(close, side) if side in close and abs(close[side][0] - pt) < 1e-9 else None
                    rows.append({"t": t1, "kind": kind, "book": bk_, "dec": dec, "res": P.grade(x, lg, mk, side, pt),
                                 "clv": (dec * cf - 1) if cf else None})
                break
        res.setdefault(lab, {})[per] = rows
        print(f"{lab} {per}: events {len(ev)}, triggers {trig}, bets {len(rows)}", flush=True)
    print("\nLAG (10-min snapshots until the book moves half of Pinnacle's move; None = never before start)")
    for b_, v in lags.items():
        got = [n for n in v if n is not None]
        print(f"  {b_}: triggers seen {len(v)} | moved within 1 snap {sum(n == 1 for n in got)} | 2-3 {sum(2 <= n <= 3 for n in got)} | "
              f"4+ {sum(n >= 4 for n in got)} | never {len(v) - len(got)}")
    print(f"\n#3 NEWS LAG (Holm bar {0.05 / (2 * len(res)):.2g}, k={2 * len(res)})")
    for lab, d in res.items():
        print(f" {lab}")
        for per in ("DISC", "VAL", "EXPL"):
            if per in d:
                for kind in ("STALE-NUMBER", "STALE-PRICE"):
                    print(P.card([r for r in d[per] if r["kind"] == kind], f"{per} {kind}"))


if __name__ == "__main__":
    main()

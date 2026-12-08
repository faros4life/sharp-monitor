#!/usr/bin/env python3
"""Start the executor AT ONCE when a fresh DOGS or 12K trigger lands (Peter, Dec 8: "yes do it"; 12K added the same
day: "yes").

WHY. A DOGS print waited for the executor's next scheduled pass. Dec 8, Philadelphia ML +127 (Kalshi, $27k): printed
13:07:18Z, in the feed 13:07:50Z, the executor started 13:12:08Z - by then no venue offered +127 or better. Sharp alerts
already wake the executor this way (sharp-monitor's wake_executor); DOGS now does too.

WHAT IT DECIDES. Nothing about the bet. It calls the DOGS lane's OWN selection (executor.dogs_select - first print per
game+market+side, the row test, the freshness window) so it cannot disagree with the lane, and asks one question: did a
selectable DOGS play print in the last WINDOW_MIN minutes, with at least the executor's MIN_LEAD_MIN to the start? If so
it writes the file `wake_executor_dogs`; the workflow then dispatches executor-dry-run. Every rule, price check, cap,
duplicate guard and the live switch stay in the executor, unchanged - an extra start can only mean an earlier look.

WINDOW_MIN is two liquidity runs wide, so a skipped run still wakes once; a print seen by two runs wakes twice at most,
which the executor's own duplicate protection absorbs (and its concurrency group queues, never overlaps).
No network, no order, no write except the flag file. Counts only in the log."""
import json
import sys
from datetime import datetime, timedelta, timezone

import executor as ex

WINDOW_MIN = 10
FLAG = "wake_executor_dogs"


def fresh_dogs(rows, now, window_min=WINDOW_MIN):
    plays, _ = ex.dogs_select(rows, now)
    out = []
    for p in plays:
        t, st = ex.iso_t(p.get("alert_utc")), ex.iso_t(p.get("start_utc"))
        if not t or not st or now - t > timedelta(minutes=window_min):
            continue
        if (st - now).total_seconds() / 60.0 < ex.MIN_LEAD_MIN:
            continue                       # the executor would refuse it inside the lead window: no point waking
        out.append(p)
    return out


def fresh_k12(rows, now, window_min=WINDOW_MIN):
    """Same question for 12K, through the lane's own producer (executor.k12_plays: k12_select's first-side, three-venue
    depth and 4-48h band). k12_plays reads the feed file itself, so it is given the path through ex.DOGS_FEED."""
    out = []
    for p in ex.k12_plays(now):
        t, st = ex.iso_t(p.get("alert_utc")), ex.iso_t(p.get("start_utc"))
        if t and st and now - t <= timedelta(minutes=window_min) and (st - now).total_seconds() / 60.0 >= ex.MIN_LEAD_MIN:
            out.append(p)
    return out


def main(now=None, path=None):
    now = now or datetime.now(timezone.utc)
    try:
        with open(path or ex.DOGS_FEED) as fh:
            a = json.load(fh)
        rows = a if isinstance(a, list) else (a.get("alerts") or [])
    except Exception as e:
        print(f"dogs wake: feed unreadable ({type(e).__name__}) - no wake (the executor's timer still runs)")
        return 0
    f = fresh_dogs(rows, now)
    feed0 = ex.DOGS_FEED
    try:
        if path:
            ex.DOGS_FEED = path
        k = fresh_k12(rows, now)
    except Exception as e:
        print(f"12k wake: check failed ({type(e).__name__}) - DOGS unaffected")
        k = []
    finally:
        ex.DOGS_FEED = feed0
    print(f"dogs wake: {len(f)} fresh DOGS trigger(s), {len(k)} fresh 12K trigger(s) in the last {WINDOW_MIN} min")
    if f or k:
        open(FLAG, "w").write(str(len(f) + len(k)))
    return len(f) + len(k)


if __name__ == "__main__":
    main()
    sys.exit(0)

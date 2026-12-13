#!/usr/bin/env python3
"""CBB OFF-LINE SCAN - are college basketball prices off Pinnacle often enough to win? (Peter, Dec 12 2:54 PM: "CBB lines
will be off, they can't be so perfect, too many games"; 2:56 PM "Do it".)

PRE-REGISTERED Dec 12, 2026, committed before this script was run on any outcome. Research only, paper only, free calls
only, no live change.

UNIVERSE: every finished NCAAB game in the fixture lists (fair_replay.fixtures) that started from REP_FROM (default
2026-11-03) to 4h ago, newest first, as many as fit in the time budget (REP_BUDGET_MIN). Not limited to money alerts.

METHOD: fair_replay.game_rows, unchanged (the Dec 2 staleness replay, Muse-registered): for each venue (Hard Rock, Novig,
ProphetX, Kalshi, Polymarket US), each market (moneyline, spread, total) and side, the venue's after-fee price is set
against Pinnacle's no-vig fair AT THE VENUE'S NUMBER (Pinnacle's own market at that number = "observed"; otherwise the
main line walked). edge = Pinnacle fair probability - venue's after-fee implied probability, in points. A CUT row enters
at the FIRST print with edge >= T; one entry per game + market + side + venue per T.

CELLS (fixed): venue x market x T, T = +1, +2, +3 points. Bettable only: entry 30+ minutes before start.
GRADING: ESPN final at the entry line (fair_replay.settle). ROI on Peter's sizing (plus money risks 1 unit, minus money
risks to win 1 unit) and flat 1 unit; CLV vs Pinnacle's close at that number shown as a measuring stick only.
HALVES: by game start, split at the median game of the sample.

LUCK BASELINE (fixed): 200 worlds where Pinnacle's CLOSE is the truth - each graded row re-drawn as a win with its own
close-fair probability (rows with no close fair are left out of the test and the baseline alike). Reported: the 95th
percentile of the best cell's units. A CELL IS A CANDIDATE only if graded n >= 100, ROI > 0 in BOTH halves (Peter sizing),
and its units beat that luck line. A candidate goes to Muse for verification and then to Peter; nothing goes live from
this script. VERDICT on ROI only (Peter, Dec 9). Counts, units and percentages only in the log."""
import json
import os
import random
import statistics as st
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone

import clv_ledger as cl
import fair_replay as fr
import hist_cache as hc

FROM = datetime.fromisoformat(os.environ.get("REP_FROM", "") or "2026-11-03").replace(tzinfo=timezone.utc)
# Dec 12 (Peter, 11:01 PM "Yes" - run more games): REP_TO bounds a batch so several batches can cover different date
# windows; each entry is also printed as one CBBROW line (no stakes, no money) so the batches can be pooled. The method,
# cells, cuts and the pre-registered bar are unchanged.
TO = (datetime.fromisoformat(os.environ["REP_TO"]).replace(tzinfo=timezone.utc)
      if (os.environ.get("REP_TO") or "").strip() else None)
BUDGET_MIN = float(os.environ.get("REP_BUDGET_MIN", "") or "150")
MAX_GAMES = int(os.environ.get("REP_MAX", "") or "100000")
CUTS = (">=+1%", ">=+2%", ">=+3%")
MIN_LEAD = 30
SIMS = 200


def peter_risk(dec):
    return 1.0 if dec >= 2 else 1.0 / (dec - 1)


def pl(r):
    d, res = r["entry_dec_after_fee"], r.get("result")
    k = peter_risk(d)
    return None if res not in ("W", "L", "P") else (k * (d - 1) if res == "W" else -k if res == "L" else 0.0)


def summ(rows):
    g = [r for r in rows if r.get("result") in ("W", "L", "P")]
    if not g:
        return None
    risk = sum(peter_risk(r["entry_dec_after_fee"]) for r in g if r["result"] != "P")
    p = sum(pl(r) for r in g)
    flat = [fr.units(r) for r in g]
    c = [r["clv_pct"] for r in g if r.get("clv_pct") is not None]
    w = sum(r["result"] == "W" for r in g)
    l_ = sum(r["result"] == "L" for r in g)
    return {"n": len(g), "w": w, "l": l_, "units": p, "roi": (p / risk) if risk else 0.0,
            "flat": st.mean(flat), "clv": st.mean(c) if c else None}


def line(name, s):
    if not s:
        return f"  {name:<34} n    0"
    clv = "-" if s["clv"] is None else f"{s['clv']:+.2f}%"
    return (f"  {name:<34} n {s['n']:4d} {s['w']}-{s['l']} ROI {100 * s['roi']:+6.1f}% ({s['units']:+6.1f}u) "
            f"flat {100 * s['flat']:+6.1f}% | CLV {clv}")


def main():
    now = datetime.now(timezone.utc)
    t_end = now + timedelta(minutes=BUDGET_MIN)
    mkmap = json.load(open(cl.MKFILE))["m"]
    hc.KEEP_MIDS = {str(mid) for mid, (s_, t_, _, _) in mkmap.items() if s_ == fr.SID["NCAAB"]
                    and t_ in ("moneyline", "spreads", "totals")}
    fx = fr.fixtures()
    todo = sorted(((cl.tp(f["start"]), fid, f) for fid, f in fx.items()
                   if f.get("lg") == "NCAAB" and cl.tp(f.get("start"))
                   and FROM <= cl.tp(f["start"]) <= min(now - hc.FINAL_AFTER, TO or now)),
                  key=lambda x: x[0], reverse=True)[:MAX_GAMES]
    print(f"CBB OFF-LINE SCAN (pre-registered Dec 12): {len(todo)} finished NCAAB games from {FROM:%Y-%m-%d}; "
          f"budget {BUDGET_MIN:.0f} min")
    books = ["pinnacle"] + list(fr.VENUES)
    rows, done, nopin, errs, stopped = [], [], 0, 0, False
    for i, (s, fid, f) in enumerate(todo):
        if datetime.now(timezone.utc) > t_end:
            stopped = True
            break
        try:
            h = hc.get_hist(fid, books, s)
            if isinstance(h, dict) and h.get("_error"):
                errs += 1
                continue
            r, _ = fr.game_rows(fid, f, "NCAAB", h, mkmap, s)
        except Exception:
            errs += 1
            continue
        if not r:
            nopin += 1
            continue
        done.append(s)
        for x in r:
            if x["view"] == "cut1" and x["cell"] in CUTS and (x.get("lead_min") or 0) >= MIN_LEAD:
                x["result"] = fr.settle(x)
                rows.append(x)
                print("CBBROW " + json.dumps({k: x.get(k) for k in ("venue", "market", "cell", "entry_dec_after_fee",
                                                                    "result", "close_fair", "clv_pct", "start_utc",
                                                                    "fair_basis", "lead_min", "fixture", "side", "line",
                                                                    "entry_am_after_fee", "edge_entry_pts")}, default=str))
        if (i + 1) % 50 == 0:
            print(f"  ... {i + 1} games read, {len(done)} with Pinnacle, {len(rows)} entries, "
                  f"{(datetime.now(timezone.utc) - now).total_seconds() / 60:.0f} min")
    print(f"games read {len(done) + nopin + errs}, with Pinnacle {len(done)}, no Pinnacle {nopin}, errors {errs}"
          + (" - STOPPED AT TIME BUDGET (newest games first)" if stopped else ""))
    if not done:
        return 0
    mid_t = sorted(done)[len(done) // 2]
    venues = sorted({r["venue"] for r in rows})
    cells = {}
    for v in venues:
        for mk in ("moneyline", "spreads", "totals"):
            for T in CUTS:
                cells[(v, mk, T)] = [r for r in rows if r["venue"] == v and r["market"] == mk and r["cell"] == T]
    # luck baseline: Pinnacle's close is the truth
    rng = random.Random(20261212)
    graded = [r for r in rows if r.get("result") in ("W", "L") and r.get("close_fair")]
    best = []
    for _ in range(SIMS):
        top = 0.0
        for k, rs in cells.items():
            u = 0.0
            for r in rs:
                if r.get("result") in ("W", "L") and r.get("close_fair"):
                    k_ = peter_risk(r["entry_dec_after_fee"])
                    u += k_ * (r["entry_dec_after_fee"] - 1) if rng.random() < r["close_fair"] else -k_
            top = max(top, u)
        best.append(top)
    luck = sorted(best)[int(.95 * (SIMS - 1))]
    print(f"entries {len(rows)} (graded with a close fair {len(graded)}); halves split at {mid_t:%Y-%m-%d %H:%M} UTC; "
          f"LUCK LINE (95th pct of the best cell, {SIMS} worlds where Pinnacle's close is right): {luck:+.1f}u")
    for (v, mk, T), rs in cells.items():
        if not rs:
            continue
        a = summ(rs)
        h1 = summ([r for r in rs if cl.tp(r["start_utc"]) < mid_t])
        h2 = summ([r for r in rs if cl.tp(r["start_utc"]) >= mid_t])
        obs = summ([r for r in rs if r.get("fair_basis") == "observed"])
        tag = ""
        if a and a["n"] >= 100 and h1 and h2 and h1["roi"] > 0 and h2["roi"] > 0:
            tag = "CANDIDATE" if a["units"] > luck else "passes halves, NOT above luck"
        print(line(f"{v} {mk} edge {T}", a) + (f"  {tag}" if tag else ""))
        print("      halves: " + (f"{100 * h1['roi']:+.1f}% n{h1['n']}" if h1 else "-") + " / "
              + (f"{100 * h2['roi']:+.1f}% n{h2['n']}" if h2 else "-")
              + (f" | Pinnacle same number only: {100 * obs['roi']:+.1f}% n{obs['n']}" if obs else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())

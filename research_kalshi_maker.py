#!/usr/bin/env python3
"""Kalshi MAKER verification (Peter, Dec 16 10:41 ET: "GO immediately ... suspect a calculation or contract
interpretation issue until independently verified"). 0 Odds API credits; public Kalshi data; no orders.

MODE=pull   NBA + NCAAB spread/total markets (2025-26 and 2026): every PRE-GAME trade with its own time, taker side,
            price and size (max_ts = true start; any trade stamped at/after start is dropped). Sharded, resumable.
MODE=verify everything below from those trades:
  1. direction  - Kalshi docs: taker_side 'yes' = buy-yes or sell-no (long YES) at yes_price; the maker holds the other
                  side at 1 - yes_price. ROI is on capital at risk: the price paid for the side held + fee.
  2. reconcile  - 20 trades (10 maker wins, 10 maker losses), re-fetched one by one from Kalshi by trade_id with the
                  market's own settlement, printed side by side with our stored copy.
  3. fair value - Pinnacle no-vig at the trade time (latest snapshot <= trade, <= 6h old) and at the close, at Kalshi's
                  exact strike: exact when Pinnacle is on that number, else a normal margin/total model around
                  Pinnacle's line (sd: NBA margin 12, total 18; NCAAB margin 11, total 15) - labelled.
  4. simulation - one resting order of OURS per market and side: sell YES at fair + X (or buy YES at fair - X),
                  X = 5 / 10 / 15c, posted at the first fair snapshot >= 1h before tip, live until tip. Filled ONLY by
                  taker volume that traded THROUGH our price (strictly worse for the taker), in time order, never
                  more than our size. Maker fee 0.0175 p(1-p). Settled on Kalshi's result. Sized at $100 / $300 /
                  $500 of capital at risk per opportunity.
  5. exclusions - in-game trades, trades with no fair within 6h, markets with no Pinnacle match.
  6. report     - both seasons, halves, economic CLV vs Pinnacle close, max drawdown, dollars at each size.
Counts, percentages and per-size dollar results of a SIMULATION only; nothing about Peter's accounts."""
import gzip
import io
import json
import math
import os
import time
from datetime import datetime, timezone

import research_kalshi_season as KS
import research_money as RM

SHARD, NSHARD = int(os.environ.get("KM_SHARD", "0")), int(os.environ.get("KM_NSHARD", "1"))
BUDGET_S = float(os.environ.get("KM_BUDGET_S", str(5.3 * 3600)))
LEAGUES = ("NBA", "NCAAB")
SD = {("NBA", "spread"): 12.0, ("NBA", "total"): 18.0, ("NCAAB", "spread"): 11.0, ("NCAAB", "total"): 15.0}
MAKER = 0.0175


def iso(v):
    return KS.iso(v)


def todo_markets(cl, bk):
    ev = RM.selections(RM.load_markets(cl, bk), RM.load_starts(cl, bk))
    out = []
    for key, e in ev.items():
        if key[1] not in LEAGUES or not e.get("start") or not e.get("teams"):
            continue
        for m in e["mk"]:
            if m["kind"] in ("spread", "total") and m.get("result") in ("yes", "no"):
                out.append({"t": m["t"], "per": key[0], "lg": key[1], "ev": key[2], "kind": m["kind"], "label": m.get("label"),
                            "title": m.get("title"), "strike": m.get("strike"), "result": m["result"], "start": e["start"],
                            "teams": list(e["teams"])})
    out.sort(key=lambda m: m["t"])
    return out


def mode_pull():
    cl, bk = RM.r2()
    todo = [m for i, m in enumerate(todo_markets(cl, bk)) if i % NSHARD == SHARD]
    key = f"research/kalshi_maker/shard{SHARD}of{NSHARD}.jsonl.gz"
    rows, done = [], set()
    try:
        rows = [json.loads(l) for l in gzip.decompress(cl.get_object(Bucket=bk, Key=key + ".partial")["Body"].read()).decode().splitlines() if l]
        done = {r["t"] for r in rows}
    except Exception:
        pass
    print(f"shard {SHARD}/{NSHARD}: {len(todo)} markets, {len(done)} already pulled", flush=True)

    def save(k):
        buf = io.BytesIO()
        with gzip.GzipFile(fileobj=buf, mode="wb") as g:
            for r in rows:
                g.write((json.dumps(r, separators=(",", ":")) + "\n").encode())
        cl.put_object(Bucket=bk, Key=k, Body=buf.getvalue())
    t0 = last = time.time()
    for m in todo:
        if m["t"] in done:
            continue
        if time.time() - t0 > BUDGET_S:
            save(key + ".partial")
            print(f"time budget hit: partial saved ({len(rows)}/{len(todo)}) - re-run resumes")
            return
        tr, dropped = [], 0
        for path in ("/markets/trades", "/historical/trades"):
            for x in KS.paged(path, "trades", ticker=m["t"], limit=1000, max_ts=int(m["start"])):
                ts = iso(x.get("created_time"))
                side = x.get("taker_side")
                c = float(x.get("count_fp") or x.get("count") or 0)
                yp = KS.px(x, "yes")
                if ts is None or side not in ("yes", "no") or not c or yp is None or x.get("ticker") not in (None, m["t"]):
                    continue
                if ts >= m["start"]:
                    dropped += 1
                    continue
                tr.append([round(ts), side[0], round(yp, 4), c, x.get("trade_id")])
            if tr:
                break
        rows.append(dict(m, trades=sorted(tr), ingame_dropped=dropped))
        if time.time() - last > KS.SAVE_EVERY:
            save(key + ".partial")
            last = time.time()
            print(f"  {len(rows)}/{len(todo)}", flush=True)
    save(key)
    try:
        cl.delete_object(Bucket=bk, Key=key + ".partial")
    except Exception:
        pass
    print(f"DONE shard {SHARD}/{NSHARD}: {len(rows)} markets, {sum(len(r['trades']) for r in rows)} pre-game trades")


if __name__ == "__main__":
    {"pull": mode_pull}[os.environ.get("MODE", "pull")]()

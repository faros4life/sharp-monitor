#!/usr/bin/env python3
"""Pro-systems #1, EXACT data (Dec 16). The first #1 run priced every trade in a 15-min bucket at the bucket's LAST price;
on thin markets a single sweep (e.g. 50c -> 82c) then books all its volume at 82c, which manufactured fake maker edges
(implied 82%, actual 34%). VOID. This re-pulls the Kalshi trades themselves, PRE-GAME ONLY (max_ts = true game start from
the Odds API events index), and stores per market a histogram of contracts by (taker side, price in cents).

Input: the money-research Kalshi files (tickers, results). Only markets that had any pre-game bucket are pulled.
Output: R2 research/kalshi_hist/shard<i>of<n>.jsonl.gz, one line per market:
  {t, ev, per, lg, kind, start, result, h: {"y57": contracts, "n43": contracts, ...}}
Resumable (.partial saved every 15 min). Public data, no key, no orders, 0 Odds API credits. Counts only in the log.
"""
import gzip
import io
import json
import os
import time

import research_kalshi_season as KS
import research_money as RM

SHARD, NSHARD = int(os.environ.get("KH_SHARD", "0")), int(os.environ.get("KH_NSHARD", "1"))
BUDGET_S = float(os.environ.get("KH_BUDGET_S", str(5.3 * 3600)))


def hist(ticker, start):
    h = {}
    for path in ("/markets/trades", "/historical/trades"):
        n = 0
        for x in KS.paged(path, "trades", ticker=ticker, limit=1000, max_ts=int(start)):
            n += 1
            ts = KS.iso(x.get("created_time"))
            side = x.get("taker_side")
            c = float(x.get("count_fp") or x.get("count") or 0)
            p = KS.px(x, side) if side in ("yes", "no") else None
            if ts is None or ts > start or not c or p is None:
                continue
            k = f"{side[0]}{int(round(p * 100))}"
            h[k] = h.get(k, 0.0) + c
        if n:
            break
    return {k: round(v, 2) for k, v in h.items()}


def main():
    cl, bk = RM.r2()
    ms = RM.load_markets(cl, bk)
    ev = RM.selections(ms, RM.load_starts(cl, bk))
    todo = []
    for key, e in ev.items():
        st = e.get("start")
        if not st or key[1] == "TENNIS":
            continue
        for m in e["mk"]:
            if m.get("result") not in ("yes", "no"):
                continue
            if not any(b[0] + RM.BUCKET <= st for b in m.get("b") or []):
                continue
            todo.append((m["t"], key, m["kind"], st, m["result"]))
    todo.sort()
    todo = [x for i, x in enumerate(todo) if i % NSHARD == SHARD]
    key = f"research/kalshi_hist/shard{SHARD}of{NSHARD}.jsonl.gz"
    rows, done = [], set()
    try:
        raw = gzip.decompress(cl.get_object(Bucket=bk, Key=key + ".partial")["Body"].read()).decode().splitlines()
        rows = [json.loads(l) for l in raw if l]
        done = {r["t"] for r in rows}
        print(f"resuming: {len(rows)} markets already pulled")
    except Exception:
        pass
    print(f"shard {SHARD}/{NSHARD}: {len(todo)} markets with pre-game trading", flush=True)

    def save(k):
        buf = io.BytesIO()
        with gzip.GzipFile(fileobj=buf, mode="wb") as g:
            for r in rows:
                g.write((json.dumps(r, separators=(",", ":")) + "\n").encode())
        cl.put_object(Bucket=bk, Key=k, Body=buf.getvalue())
    t0 = last = time.time()
    for i, (tk, k, kind, st, res) in enumerate(todo):
        if tk in done:
            continue
        if time.time() - t0 > BUDGET_S:
            save(key + ".partial")
            print(f"time budget hit: partial saved ({len(rows)} of {len(todo)}) - re-run resumes")
            return
        rows.append({"t": tk, "ev": k[2], "per": k[0], "lg": k[1], "kind": kind, "start": st, "result": res,
                     "h": hist(tk, st)})
        if time.time() - last > KS.SAVE_EVERY:
            save(key + ".partial")
            last = time.time()
            print(f"  {len(rows)}/{len(todo)} markets", flush=True)
    save(key)
    try:
        cl.delete_object(Bucket=bk, Key=key + ".partial")
    except Exception:
        pass
    print(f"DONE shard {SHARD}/{NSHARD}: {len(rows)} markets, {sum(len(r['h']) for r in rows)} price levels")


if __name__ == "__main__":
    main()

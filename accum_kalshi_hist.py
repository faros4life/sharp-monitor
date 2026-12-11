#!/usr/bin/env python3
"""ACCUMULATION - Kalshi historical trade backfill (Peter, Dec 11 12:14 PM: "Prioritize ... Kalshi historical backfill").

Kalshi publishes every executed trade per market - trade_id, count, yes/no price, taker_side, created_time - and keeps
them after settlement (capture probe, Dec 11: a market settled a week earlier still returned 1,000+ prints with a
cursor). That makes fills (trades) separable from cancellations (depth that vanished with no trade) on PAST alerts.

Universe: every Kalshi market ticker that appears in the stored liquidity record (alerts, alert archive, moves, move
archive, history; main monitor and liquidity-extra; moves via their archive). Stored every 30 minutes (Peter, Dec 11):
the part file and the progress go up together, so a lost runner loses at most the last half hour. Order: NFL, NBA, NHL, NCAAF, then college basketball, tennis and
the rest; newest first inside a league. Per ticker: the market itself (one "market" line, raw - strike, subtitle,
close time, result) and every trade, cursor-paged ("trade" lines, raw). Resumable: progress (done tickers, and the
cursor of a ticker cut by the time budget) lives in the accum-state release and advances only after the part file is
stored in the accum-kalshi-hist release. Public calls only, own runner. Stop switch ACCUM_CAPTURE=off.
Counts and bytes only in the log."""
import glob
import gzip
import json
import os
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import accum_store as st

KALSHI = os.environ.get("KALSHI_API", "") or "https://api.elections.kalshi.com/trade-api/v2"
BUDGET_S = float(os.environ.get("ACCUM_BUDGET_S", "") or "3000")
CHECKPOINT_S = float(os.environ.get("ACCUM_CHECKPOINT_S", "") or "1800")   # Peter, Dec 11: "SAVE EVERY 30 MINUTES"
SLEEP = 0.07
ORDER = ("KXNFL", "KXNBA", "KXNHL", "KXNCAAF", "KXNCAAMB", "KXATP", "KXWTA")


def get(path, params=None):
    url = KALSHI + path + ("?" + urllib.parse.urlencode(params) if params else "")
    for i in range(5):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "accum-collector/1.0", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as x:
            if x.code == 404:
                return None
            if x.code == 429 and i < 4:
                time.sleep(2 * (i + 1))
                continue
            if i == 4:
                raise
        except Exception:
            if i == 4:
                raise
            time.sleep(1 + i)
        finally:
            time.sleep(SLEEP)


def tickers():
    seen = {}
    def add(rows):
        for a in rows if isinstance(rows, list) else []:
            r = a.get("ref") if isinstance(a, dict) else None
            if isinstance(r, dict) and r.get("market_ticker"):
                t = r["market_ticker"]
                ts = str(a.get("alerted_utc") or a.get("first_seen_utc") or "")
                if ts > seen.get(t, ""):
                    seen[t] = ts
    for d in ("liquidity", "liquidity-extra"):
        # the hot moves file is not read (test_early_prefetch keeps it to the monitor alone); its markets reach the
        # archive read below within 3 days, so the backfill still gets them
        try:
            add(json.load(open(f"{d}/alerts.json")).get("alerts") or [])
        except (OSError, ValueError):
            pass
        for f in glob.glob(f"{d}/alerts_archive/*.json") + glob.glob(f"{d}/moves_archive/*.json"):
            try:
                x = json.load(open(f))
                add(x if isinstance(x, list) else (x.get("alerts") or x.get("moves") or []))
            except (OSError, ValueError):
                pass
        try:
            add([json.loads(l) for l in open(f"{d}/history.jsonl") if l.strip()])
        except (OSError, ValueError):
            pass
    def rank(t):
        p = next((i for i, pre in enumerate(ORDER) if t.startswith(pre)), len(ORDER))
        return (p, "".join(chr(255 - ord(c)) for c in seen[t][:19]))   # newest first inside a league
    return sorted(seen, key=rank)


def main():
    t0 = time.time()
    allt = tickers()
    state = st.get_state("kalshi_hist_state.json", {"done": [], "cursor": {}})
    done, cur = set(state.get("done") or []), dict(state.get("cursor") or {})
    todo = [t for t in allt if t not in done]
    cap = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    n = {"tk": 0, "tr": 0, "miss": 0, "err": 0, "parts": 0, "bytes": 0, "part_tr": 0}
    td = tempfile.mkdtemp()
    part = {"fo": None, "path": None, "t": time.time()}

    def open_part():
        part["path"] = os.path.join(td, f"kalshi-hist-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.jsonl.gz")
        part["fo"], part["t"], n["part_tr"] = gzip.open(part["path"], "wt", compresslevel=6), time.time(), 0

    def flush():
        """Close the part, store it, then advance the state - every 30 minutes and at the end (Peter, Dec 11)."""
        part["fo"].close()
        if n["part_tr"] or n["miss"]:
            st.upload(st.PRIMARY_REPO, "accum-kalshi-hist", part["path"], clobber=False)
            n["parts"] += 1
            n["bytes"] += os.path.getsize(part["path"])
        os.remove(part["path"])
        st.put_state("kalshi_hist_state.json", {"done": sorted(done), "cursor": cur})

    open_part()
    for t in todo:
        if time.time() - t0 > BUDGET_S:
            break
        try:
            if t not in cur:
                m = get(f"/markets/{t}")
                if m is None:
                    n["miss"] += 1
                    done.add(t)
                    continue
                part["fo"].write(json.dumps({"kind": "market", "ex": "kalshi", "cap_utc": cap, "raw": m.get("market", m)},
                                            separators=(",", ":")) + "\n")
            c = cur.get(t)
            while True:
                d = get("/markets/trades", dict({"ticker": t, "limit": 1000}, **({"cursor": c} if c else {})))
                tr = (d or {}).get("trades") or []
                for x in tr:
                    part["fo"].write(json.dumps({"kind": "trade", "ex": "kalshi", "cap_utc": cap, "raw": x},
                                                separators=(",", ":")) + "\n")
                n["tr"] += len(tr)
                n["part_tr"] += len(tr)
                c = (d or {}).get("cursor") or None
                if not c or not tr:
                    cur.pop(t, None)
                    done.add(t)
                    break
                cur[t] = c                       # where this ticker resumes if the part is stored now
                if time.time() - t0 > BUDGET_S:
                    break
                if time.time() - part["t"] > CHECKPOINT_S:
                    flush()
                    open_part()
            n["tk"] += 1
        except Exception:
            n["err"] += 1
        if time.time() - part["t"] > CHECKPOINT_S:
            flush()
            open_part()
    flush()
    left = len([t for t in allt if t not in done])
    print(f"KALSHI BACKFILL: tickers in the record {len(allt)}, done {len(done)} (this run {n['tk']}, not found "
          f"{n['miss']}, errors {n['err']}), left {left}; trades this run {n['tr']}, parts stored {n['parts']} "
          f"({n['bytes'] / 1e6:.1f} MB), {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()

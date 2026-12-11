#!/usr/bin/env python3
"""ACCUMULATION - Novig trade prints, captured forward (Peter, Dec 11 12:14 PM: "Prioritize Novig capture").

Novig publishes every executed trade of a market (tradeId, outcomeId, price, qty, takeId, ts) at
/v3/public/catalog/markets/{id}/trades - but ONLY while the market exists: a market settled a week ago answers 404
(capture probe, Dec 11). So prints must be collected before settlement or they are gone.

Each run: Novig's catalog (the same public read the monitor uses) for events in the monitored leagues that start
between 8h ago and the end of tomorrow ET; every MONEY / SPREAD / TOTAL market (main and alternate lines) with
volume > 0; its trades, paged; only prints newer than the last one stored for that market (state in the accum-state
release). Written as one gzip JSONL file per run - a "market" line (the raw catalog market: outcomes, strike, volume,
open interest) for every market with new prints, then one "trade" line per new print - with the exchange's own
timestamp (ts, ms UTC) untouched and our capture time (cap_utc, UTC). Uploaded to the accum-run-YYYYMMDD release; the
state advances only after the data file is stored, so a failed upload is re-fetched next run, never lost.

Separate workflow, own runner, own schedule, public calls only - it shares nothing with the live monitor. Stop switch:
repo variable ACCUM_CAPTURE=off (the workflow does not start). Counts and bytes only in the log."""
import gzip
import json
import os
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import accum_store as st

NOVIG = os.environ.get("NOVIG_API", "") or "https://api.novig.com"
ET = ZoneInfo("America/New_York")
LEAGUES = {x.strip().upper() for x in (os.environ.get("ACCUM_LEAGUES", "") or
                                       "NFL,NCAAF,NBA,NHL,NCAAB,MLB").split(",") if x.strip()}
TYPES = {"MONEY", "SPREAD", "TOTAL"}
BUDGET_S = float(os.environ.get("ACCUM_BUDGET_S", "") or "600")
SLEEP = 0.08


def get(path, params=None):
    url = NOVIG + path + ("?" + urllib.parse.urlencode(params) if params else "")
    for i in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "accum-collector/1.0", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as x:
            if x.code == 404:
                return None
            if x.code == 429 and i < 3:
                time.sleep(3 * (i + 1))
                continue
            if i == 3:
                raise
        except Exception:
            if i == 3:
                raise
            time.sleep(1)
        finally:
            time.sleep(SLEEP)


def paged(path, params, key="items", pages=40):
    out, after = [], None
    for _ in range(pages):
        d = get(path, dict(params, **({"after": after} if after else {})))
        if d is None:
            break
        out += d.get(key) or []
        after = d.get("next")
        if not after:
            break
    return out


def main():
    t0 = time.time()
    now = datetime.now(timezone.utc)
    lo = int((now - timedelta(hours=8)).timestamp() * 1000)
    end = datetime.combine(now.astimezone(ET).date() + timedelta(days=2), datetime.min.time(), ET)
    hi = int(end.timestamp() * 1000)
    evs = paged("/v3/public/catalog/events", {"startsAfter": lo, "startsBefore": hi, "limit": 5000})
    mks = paged("/v3/public/catalog/markets", {"startsAfter": lo, "startsBefore": hi, "limit": 5000})
    lg_of = {e["eventId"]: (e.get("league") or "").upper().strip() for e in evs if e.get("eventId")}
    cand = [m for m in mks if lg_of.get(m.get("eventId")) in LEAGUES and (m.get("marketType") or "").upper() in TYPES
            and (m.get("volume") or 0) > 0]
    cand.sort(key=lambda m: m.get("startsTs") or 0)       # soonest first: those settle first
    state = st.get_state("novig_trades_state.json", {})
    new_state = dict(state)
    cap = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    n_mk = n_new = n_err = 0
    skipped_budget = 0
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, f"novig-trades-{now:%Y%m%dT%H%M%SZ}.jsonl.gz")
        with gzip.open(path, "wt", compresslevel=6) as fo:
            for m in cand:
                if time.time() - t0 > BUDGET_S:
                    skipped_budget += 1
                    continue
                mid = m["marketId"]
                try:
                    tr = paged(f"/v3/public/catalog/markets/{mid}/trades", {"limit": 1000})
                except Exception:
                    n_err += 1
                    continue
                n_mk += 1
                last = (state.get(mid) or [0, []])
                fresh = [x for x in tr if (x.get("ts") or 0) > last[0]
                         or ((x.get("ts") or 0) == last[0] and x.get("tradeId") not in last[1])]
                if not fresh:
                    continue
                fo.write(json.dumps({"kind": "market", "ex": "novig", "cap_utc": cap, "league": lg_of.get(m["eventId"]),
                                     "raw": m}, separators=(",", ":")) + "\n")
                for x in sorted(fresh, key=lambda x: x.get("ts") or 0):
                    fo.write(json.dumps({"kind": "trade", "ex": "novig", "cap_utc": cap, "marketId": mid,
                                         "raw": x}, separators=(",", ":")) + "\n")
                n_new += len(fresh)
                mx = max(x.get("ts") or 0 for x in tr)
                new_state[mid] = [mx, [x.get("tradeId") for x in tr if (x.get("ts") or 0) == mx]]
        size = os.path.getsize(path)
        # prune state for markets that started more than 3 days ago (they are settled and answer 404)
        cut = (now - timedelta(days=3)).timestamp() * 1000
        live_ids = {m["marketId"] for m in mks}
        new_state = {k: v for k, v in new_state.items() if k in live_ids or (v[0] or 0) > cut}
        if n_new:
            st.upload(st.PRIMARY_REPO, f"accum-run-{now:%Y%m%d}", path)
        st.put_state("novig_trades_state.json", new_state)
    print(f"NOVIG TRADES: events in leagues {sum(1 for v in lg_of.values() if v in LEAGUES)}, markets with volume "
          f"{len(cand)}, read {n_mk}, new prints {n_new}, file {size / 1e3:.0f} KB, read errors {n_err}, "
          f"left for next run (time budget) {skipped_budget}, {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()

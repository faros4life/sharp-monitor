#!/usr/bin/env python3
"""KALSHI POSITIONS + OPEN-ORDERS SNAPSHOT - READ-ONLY at the venue (Dec 12, 2026, Muse's reconcile ask).

The 12K v2 Kings -1.5 resting bid filled on Novig with no FILLED email, and Muse's tracker only caught it from Peter's
screenshot. Muse now reconciles every 30 minutes against the Novig snapshots in the private runner repo. Kalshi had no
equivalent file, so a Kalshi fill whose email is lost had the same hole. This publishes, on the same pattern:

  snapshot/kalshi_positions.json    every market with contracts held (ticker, side, contracts, cost, average price)
  snapshot/kalshi_open_orders.json  every resting order (client id, ticker, side, limit, contracts, filled, status, expiry)

into the PRIVATE runner repo (faros4life/novig-runner) through registry.put_json (REGISTRY_TOKEN), never into this
public repo. Venue calls are GET only (test_kalshi_snapshot.py asserts it from the AST). A failed or incomplete venue
read is written as ok=false with a reason and NO rows: unknown is never "nothing held".
Public log: counts only.

NOT WIRED (Dec 12): venue_snapshots.py (venue-snapshots.yml) owns snapshot/kalshi_*.json in the complete/why/updated_utc
schema Muse reconciles against. Do not schedule this file as well - two writers on one path flip the schema.
"""
import sys
from datetime import datetime, timezone

import book_live
import kalshi_open_orders as koo

POS_PATH = "snapshot/kalshi_positions.json"
ORD_PATH = "snapshot/kalshi_open_orders.json"
MAX_PAGES = 20


def num(d, *keys):
    """First key that parses as a number. '_dollars' keys are dollars; plain price/exposure keys are cents."""
    for k in keys:
        v = d.get(k)
        if v in (None, ""):
            continue
        try:
            x = float(v)
        except (TypeError, ValueError):
            continue
        return x / 100 if (k.endswith(("_price", "exposure", "cost")) and not k.endswith("_dollars")) else x
    return None


def list_positions(call=None):
    """(market positions with contracts held, None) on a COMPLETE read, or (None, reason)."""
    call = call or book_live._k_call
    out, cursor = [], None
    for _ in range(MAX_PAGES):
        params = {"limit": 200, "count_filter": "position"}
        if cursor:
            params["cursor"] = cursor
        try:
            code, resp = call("GET", "/portfolio/positions", params)
        except Exception as ex:
            return None, f"Kalshi positions call failed ({type(ex).__name__})"
        if code != 200 or not isinstance(resp, dict) or not isinstance(resp.get("market_positions"), list):
            return None, f"Kalshi positions unreadable (HTTP {code})"
        out += resp["market_positions"]
        cursor = resp.get("cursor") or None
        if not cursor:
            return out, None
    return None, f"Kalshi positions did not finish within {MAX_PAGES} pages"


def position_row(p):
    """Signed position: positive = YES contracts, negative = NO. Cost = Kalshi's market exposure (dollars)."""
    q = num(p, "position_fp", "position") or 0.0
    cost = num(p, "market_exposure_dollars", "market_exposure")
    n = abs(q)
    return {"ticker": p.get("ticker"), "event_ticker": p.get("event_ticker") or str(p.get("ticker") or "").rsplit("-", 1)[0],
            "side": "yes" if q > 0 else "no", "contracts": n, "cost": cost,
            "avg_price": round(cost / n, 4) if cost is not None and n else None,
            "resting_orders_count": p.get("resting_orders_count"),
            "last_updated": p.get("last_updated_ts")}


def order_row(o):
    side = str(o.get("side") or "").lower()
    lim = num(o, f"{side}_price_dollars", f"{side}_price") if side in ("yes", "no") else None
    return {"order_id": o.get("order_id"), "client_order_id": o.get("client_order_id"), "ticker": o.get("ticker"),
            "side": side, "action": o.get("action"), "limit_price": lim,
            "contracts": num(o, "initial_count_fp", "initial_count"),
            "filled_contracts": num(o, "fill_count_fp", "fill_count"),
            "remaining_contracts": num(o, "remaining_count_fp", "remaining_count"),
            "status": o.get("status"), "expiry": o.get("expiration_time"), "created": o.get("created_time")}


def build(call=None, now=None):
    """-> (positions_doc, orders_doc). Pure apart from the injected venue call."""
    ts = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    pos, perr = list_positions(call)
    rows = [position_row(p) for p in (pos or [])] if pos is not None else []
    rows = [r for r in rows if r["contracts"] > 0]
    ords, oerr = koo.list_resting(call or book_live._k_call)
    orows = [order_row(o) for o in (ords or [])] if ords is not None else []
    return ({"snapshot_utc": ts, "venue": "kalshi", "ok": pos is not None, "error": perr, "n": len(rows), "positions": rows},
            {"snapshot_utc": ts, "venue": "kalshi", "ok": ords is not None, "error": oerr, "n": len(orows), "orders": orows})


def main():
    import os
    import registry as rg
    if not (os.environ.get("KALSHI_KEY_ID") and os.environ.get("KALSHI_PRIVATE_KEY")):
        print("Kalshi credentials missing - snapshot not written")
        return 1
    if not rg.enabled():
        print("no REGISTRY_TOKEN - snapshot not written")
        return 1
    pdoc, odoc = build()
    w1 = rg.put_json(POS_PATH, pdoc, message=f"Kalshi positions snapshot {pdoc['snapshot_utc']}")
    w2 = rg.put_json(ORD_PATH, odoc, message=f"Kalshi open orders snapshot {odoc['snapshot_utc']}")
    print(f"Kalshi snapshot {pdoc['snapshot_utc']}: positions read {'OK' if pdoc['ok'] else 'FAILED'} ({pdoc['n']}), "
          f"open orders read {'OK' if odoc['ok'] else 'FAILED'} ({odoc['n']}); written {int(w1)}+{int(w2)} of 2")   # counts only
    return 0 if (pdoc["ok"] and odoc["ok"] and w1 and w2) else 1


if __name__ == "__main__":
    sys.exit(main())

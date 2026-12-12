#!/usr/bin/env python3
"""Kalshi snapshot (Dec 12). Offline: the venue is stubbed. Proves GET-only at the venue, every page read, fail-closed
on an incomplete read (ok=false, no rows), and the per-row fields Muse's reconcile asked for."""
import ast
import os
import re
import sys
from datetime import datetime, timezone

import kalshi_snapshot as ks

FAILED = []


def ok(name, cond, got=""):
    print(("PASS  " if cond else "FAIL  ") + name + (f"   got: {got}" if not cond and got != "" else ""))
    if not cond:
        FAILED.append(name)


SRC = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "kalshi_snapshot.py")).read()
tree = ast.parse(SRC)
strs = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
calls = {getattr(n.func, "attr", getattr(n.func, "id", "")) for n in ast.walk(tree) if isinstance(n, ast.Call)}
ok("venue READ-ONLY: no POST/PUT/PATCH/DELETE string", not {"POST", "PUT", "PATCH", "DELETE"} & strs)
ok("never calls a place or cancel function", not any(re.search(r"(^|_)place|cancel", c) for c in calls), calls)
ok("writes only the two snapshot paths in the private repo",
   ks.POS_PATH == "snapshot/kalshi_positions.json" and ks.ORD_PATH == "snapshot/kalshi_open_orders.json"
   and "put_json" in calls)


def venue(pos_pages, ord_pages):
    pi, oi = iter(pos_pages), iter(ord_pages)

    def call(method, path, params=None):
        assert method == "GET", method
        return next(pi) if path == "/portfolio/positions" else next(oi)
    return call


NOW = datetime(2026, 12, 12, 16, 0, tzinfo=timezone.utc)
P1 = {"market_positions": [{"ticker": "KXNFLSPREAD-26DEC13LVDEN-LV3", "event_ticker": "KXNFLSPREAD-26DEC13LVDEN",
                            "position_fp": "250.00", "market_exposure_dollars": "117.5000", "resting_orders_count": 0}],
      "cursor": "c1"}
P2 = {"market_positions": [{"ticker": "KXNHLGAME-26DEC12LASJ-SJ", "position": -40, "market_exposure": 2200},
                           {"ticker": "KXZERO-X", "position": 0, "market_exposure": 0}], "cursor": ""}
O1 = {"orders": [{"order_id": "o1", "client_order_id": "cid-1", "ticker": "KXNHLGAME-26DEC12LASJ-SJ", "side": "no",
                  "action": "buy", "no_price_dollars": "0.4600", "initial_count_fp": "100.00", "fill_count_fp": "30.00",
                  "remaining_count_fp": "70.00", "status": "resting", "expiration_time": "2026-12-13T02:30:00Z"}],
      "cursor": ""}
pd, od = ks.build(venue([(200, P1), (200, P2)], [(200, O1)]), NOW)
ok("positions: every page read, zero-contract rows dropped", pd["ok"] and pd["n"] == 2, pd)
a, b = pd["positions"]
ok("YES position: side, contracts, cost, avg price", (a["side"], a["contracts"], a["cost"], a["avg_price"]) ==
   ("yes", 250.0, 117.5, 0.47), a)
ok("NO position from legacy cents fields", (b["side"], b["contracts"], b["cost"], b["avg_price"]) == ("no", 40.0, 22.0, 0.55), b)
ok("event ticker derived when absent", b["event_ticker"] == "KXNHLGAME-26DEC12LASJ", b)
r = od["orders"][0]
ok("open order: client id, side, limit, contracts, filled, status, expiry",
   (r["client_order_id"], r["side"], r["limit_price"], r["contracts"], r["filled_contracts"], r["status"], r["expiry"]) ==
   ("cid-1", "no", 0.46, 100.0, 30.0, "resting", "2026-12-13T02:30:00Z"), r)
ok("legacy cents limit price", ks.order_row({"side": "yes", "yes_price": 47})["limit_price"] == 0.47)

pd, od = ks.build(venue([(500, {})], [(200, O1)]), NOW)
ok("positions HTTP error: ok=false, NO rows (unknown is not empty)", pd["ok"] is False and pd["positions"] == [] and pd["error"])
ok("an orders read is independent of a failed positions read", od["ok"] and od["n"] == 1)
pd, od = ks.build(venue([(200, {"market_positions": [], "cursor": ""})], [(200, {"cursor": ""})]), NOW)
ok("empty account is a complete read of zero", pd["ok"] and pd["n"] == 0)
ok("orders missing field: ok=false, no rows", od["ok"] is False and od["orders"] == [])
endless = lambda m, p, params=None: (200, {"market_positions": [{"ticker": "x", "position": 1}], "cursor": "again"})  # noqa: E731
ok("paging that never ends: UNKNOWN, not partial", ks.list_positions(endless)[0] is None)

print(f"\n{'ALL PASS' if not FAILED else f'{len(FAILED)} FAILED'}")
sys.exit(1 if FAILED else 0)

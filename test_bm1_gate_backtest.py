#!/usr/bin/env python3
"""Dec 7: the BM1 price-gate backtest's pure pieces (hr_lag_verify PART=bm1gate)."""
import sys
from datetime import datetime, timedelta, timezone

import hr_lag_verify as hv

F = 0


def ok(c, m):
    global F
    print(("PASS " if c else "FAIL ") + m)
    F += 0 if c else 1


t0 = datetime(2026, 12, 1, 18, tzinfo=timezone.utc)
pts = [(t0, 1.90, "kalshi"), (t0 + timedelta(minutes=4), 1.95, "novig.us"), (t0 + timedelta(minutes=9), 2.00, "prophetx")]
ok(hv.bm1g_first_at_fair(pts, 1.95)[2] == "novig.us", "B takes the FIRST bot price at fair, not the best later one")
ok(hv.bm1g_first_at_fair(pts, 2.05) is None, "no bot price at fair -> no B taker fill")
ok(hv.bm1g_first_at_fair(pts, None) is None, "unknown fair -> no B fill (never guessed)")
ok(hv.bm1g_units("W", 1.8) == (1.0, 1.25), "to-win sizing: a win at 1.80 nets 1u on 1.25u risked")
ok(hv.bm1g_units("L", 2.5)[0] == -1 / 1.5, "a loss at 2.50 costs the risk (0.67u)")
ok(hv.bm1g_units("P", 1.9)[0] == 0.0, "a push nets 0")


def row(fx, side, t, mkt="totals"):
    return {"fixture": fx, "side": side, "market": mkt, "g": {"flag_utc": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "A": {"net": 1.9}}}


rs = [row("g1", "Over", t0), row("g1", "Under", t0 + timedelta(minutes=5))]
rs += [row(f"h{i}", "Over", t0 + timedelta(minutes=10 + i)) for i in range(12)]
p, capped, confl = hv.bm1g_execute(rs, lambda r: r["g"]["A"])
ok(confl == 1, "conflict guard: the other side of a market already played is blocked")
ok(capped == 3 and len(p) == 10, "daily cap: 10 plays per ET day")
sys.exit(1 if F else 0)

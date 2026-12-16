"""Dec 16: H11 exact entry - lookups deduplicated, run in parallel, and a failed read is counted apart from no trade."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import research_money as RM
import research_kalshi_season as KS
from datetime import datetime, timezone
calls = []
def fake(e, side, t0):
    calls.append((side, t0))
    if t0 == 3:
        KS._TL.n = getattr(KS._TL, "n", 0) + 1
        return None
    return 0.4 if t0 == 1 else None
RM.h11_entry = fake
RM.EVREF.update({"k": {}})
RM.h11_prefetch([("k", 0, 1), ("k", 0, 1), ("k", 1, 2), ("k", 0, 3)], workers=4)
assert len(calls) == 3, calls
assert RM._H11_CACHE[("k", 0, 1)] == (0.4, False)
assert RM._H11_CACHE[("k", 1, 2)] == (None, False)
assert RM._H11_CACHE[("k", 0, 3)] == (None, True)
# hit rule unchanged: days d1,d2,d3 consecutive -> 2-in-a-row at d2, 3-in-a-row at d3, any at d3
ts = [datetime(2026, 1, d, 18, tzinfo=timezone.utc).timestamp() for d in (5, 6, 7)]
h = RM.h11_hits(ts)
assert h == [("2 days in a row", ts[1]), ("3 days in a row", ts[2]), ("3+ days (any)", ts[2])], h
print("test_h11_prefetch: OK")
# nested windows return the same earliest trade as one full-window scan, and stop early
import importlib
RM2 = importlib.reload(RM)
class M: pass
trades = [(1000 + 3000, "yes", 0.41), (1000 + 5000, "yes", 0.39), (1000 + 300, "no", 0.5)]
seen = []
def paged(path, key, **q):
    seen.append(q["max_ts"])
    if path != "/markets/trades":
        return
    for ts, side, p in trades:
        if q["min_ts"] <= ts <= q["max_ts"]:
            yield {"created_time": datetime.fromtimestamp(ts, timezone.utc).isoformat(), "taker_side": side, "yes_price_dollars": p, "p": p}
KS.paged = paged
KS.px = lambda x, w: x["p"]
RM2.LM.team_side = lambda *a, **k: 0
e = {"start": 1000 + 7200 + 500, "teams": ["A", "B"], "mk": [{"kind": "moneyline", "t": "T", "label": "A"}]}
assert RM2.h11_entry(e, 0, 1000) == 0.41, "earliest YES lift in the full window"
assert seen[0] == 1600 and 8200 not in seen, seen   # stopped at the 1 h window
print("test_h11_prefetch windows: OK")

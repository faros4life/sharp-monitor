#!/usr/bin/env python3
"""Past-game reservation legs are cleared; unknown and upcoming ones are kept (Peter, Nov 29). OFFLINE."""
import sys
from datetime import datetime, timedelta, timezone
import registry as R
OK, BAD = [], []
def ck(n, g, w): (OK if g == w else BAD).append(n); print(("  ok   " if g == w else "  FAIL ") + f"{n}: got {g!r} want {w!r}")
now = datetime(2026, 11, 29, 14, 0, tzinfo=timezone.utc)
iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")
def data(legs, orders):
    return {"orders": orders, "unit_reservations": {"legs": legs}}
L = lambda k, **kw: dict({"key": k, "leg_id": k, "status": "open"}, **kw)
O = lambda k, st: {"key": k, "start_utc": iso(st)}

d = data([L("nba|okc @ mil|total|under")], [O("NBA|OKC @ MIL|total|UNDER", now - timedelta(hours=20))])
ck("a game that started 20h ago is cleared", R._clear_past_legs(d, now)[0], 1)
d = data([L("nfl|sea @ sf|side|sf")], [O("12k|NFL|SEA @ SF|side|SF", now + timedelta(hours=7))])
ck("an upcoming game is kept (lane-prefixed row matched)", R._clear_past_legs(d, now), (0, 0, 1))
d = data([L("nfl|ten @ jax|total|under")], [O("NFL|TEN @ JAX|total|UNDER", now - timedelta(hours=2))])
ck("inside the 6h grace the leg is kept", R._clear_past_legs(d, now)[0], 0)
d = data([L("nba|old|total|under")], [])
r = R._clear_past_legs(d, now)
ck("unknown start: kept and stamped on first sight", (r, "seen_utc" in d["unit_reservations"]["legs"][0]), ((0, 1, 1), True))
d = data([L("nba|old|total|under", seen_utc=iso(now - timedelta(days=5)))], [])
ck("unknown start seen 5 days ago is cleared", R._clear_past_legs(d, now)[0], 1)
d = data([L("nba|old|total|under", seen_utc=iso(now - timedelta(days=1)))], [])
ck("unknown start seen 1 day ago is kept", R._clear_past_legs(d, now)[0], 0)
d = data([L("nba|okc @ mil|total|under")], [O("NBA|OKC @ MIL|total|UNDER", now - timedelta(hours=20))])
R._clear_past_legs(d, now)
ck("idempotent on re-apply (CAS retry)", R._clear_past_legs(d, now), (0, 0, 0))
ck("no unit_reservations block is a no-op", R._clear_past_legs({"orders": []}, now), (0, 0, 0))
ck("_row_day falls back to run_start_utc", R._row_day({"run_start_utc": "2026-11-14T03:30:00Z"}), "2026-11-14")
ck("_row_day falls back to alert_utc", R._row_day({"alert_utc": "2026-11-13T14:20:13Z"}), "2026-11-13")
ck("_row_day with nothing is still undated (kept)", R._row_day({}), "")
print(f"\nPASS {len(OK)}   FAIL {len(BAD)}"); sys.exit(1 if BAD else 0)

#!/usr/bin/env python3
"""A rest-only play carries the basis rest_revalidate needs (Peter, Nov 29). OFFLINE.

MEASURED: Board V4 NBA Boston vs San Antonio Over 214.5 (-104), 10:06 ET - "RESTING BID NOT PLACED ...
no revalidation basis recorded - fail closed" on Novig AND Kalshi. reval was stamped only on WOULD PLACE,
but resting exists for exactly the price-miss SKIPs, so every rest-only bid failed closed."""
import re, sys
import executor as ex
OK, BAD = [], []
def ck(n, g, w): (OK if g == w else BAD).append(n); print(("  ok   " if g == w else "  FAIL ") + f"{n}: got {g!r} want {w!r}")
src = open("executor.py").read()
s, e = src.index("def evaluate("), src.index("def fmt_line(")
ev = src[s:e]
for why in ('reason=f"price: nothing at {cents_worse(alert_af, DOGS_TOL_CENTS)', 'reason=f"price: nothing at or better than',
            'reason=f"price cap: best take is'):
    i = ev.index(why)
    ck("price-miss return carries reval: " + why[8:40], "reval=_reval" in ev[ev.rfind("return dict(", 0, i):i], True)
ck("the take carries the same basis", "reval=_reval)" in ev, True)
ck("the basis is built once, before the price checks", ev.index("_reval = {") < ev.index("if not cands:"), True)
ok, why, _ = ex.rest_revalidate({"verdict": "SKIP"}, "novig", 214.5)
ck("a row with NO basis still fails closed (gate intact)", (ok, why), (False, "no revalidation basis recorded - fail closed"))
print(f"\nPASS {len(OK)}   FAIL {len(BAD)}"); sys.exit(1 if BAD else 0)

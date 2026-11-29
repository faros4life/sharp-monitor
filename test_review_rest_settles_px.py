#!/usr/bin/env python3
"""The resting path settles a read ProphetX fill in the shared ledger first (Peter, Nov 29). OFFLINE.
MEASURED: DOGS NFL Jets -6.5 - ProphetX filled $140.85 of a $300 unit; its ledger leg kept the full $300
(status filled, not terminal_verified), counting 1.0u used, so no remainder could rest on Novig."""
import sys
import review_unit_reservation as R
OK, BAD = [], []
def ck(n, g, w): (OK if g == w else BAD).append(n); print(("  ok   " if g == w else "  FAIL ") + f"{n}: got {g!r} want {w!r}")
L = {"key": "k", "leg_id": "a", "status": "filled", "asked_stake": 300.0, "filled_stake": 140.85, "american": 101, "unit": 300.0}
ck("the production leg (unverified) holds the whole unit", R.remaining_mixed([L], "k"), 0.0)
ck("settled to its read fill, the unfilled part is free", round(R.remaining_mixed([dict(L, terminal_verified=True)], "k"), 2) > 0.5, True)
src = open("executor.py").read()
i = src.index("def rest_bid(r):"); j = src.index("_committed, _cwhy = committed_risk(_pkey)", i)
ck("rest_bid settles the ProphetX fill before sizing", "_remainder_settle_first(" in src[i:j], True)
k = src.index("def _remainder_settle_first(")
ck("settle still demands a READ fill", 'first.get("fills_read") is not True' in src[k:k + 1500], True)
ck("settle still touches ProphetX only", 'lv.get("book") != "prophetx"' in src[k:k + 1500], True)
print(f"\nPASS {len(OK)}   FAIL {len(BAD)}"); sys.exit(1 if BAD else 0)

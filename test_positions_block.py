#!/usr/bin/env python3
"""Dec 17 (Peter, 3:41 PM): unreadable positions block EVERY live order path on every venue - takes, resting bids,
BM1 re-posts / replacements and partial-fill remainders - and cancels are untouched. Pure: no venue, no registry."""
import os
import sys

import executor as ex

OK, BAD = [], []


def ck(n, g, w):
    (OK if g == w else BAD).append(n)
    print(("  ok   " if g == w else "  FAIL ") + f"{n}: got {g!r} want {w!r}")


ex.journal_latch_why = lambda: ""
ex.tg_push = lambda *a, **k: (True, True)
take = {"play": {"source": "board", "sport": "NBA", "game": "A @ B", "start_utc": "2030-01-01T00:00:00Z"},
        "live": {"lane": "board", "go": True, "book": "kalshi", "risk": 100.0}, "entry": {"price_after_fee": -110}}
rest = {"play": {"source": "bm1", "sport": "NFL", "game": "A @ B", "start_utc": "2030-01-01T00:00:00Z"},
        "live": {"lane": "bm1", "bm1_rest_only": True}, "entry": {"price_after_fee": -110}}
remainder = {"play": {"source": "rules", "sport": "NBA", "game": "A @ B", "start_utc": "2030-01-01T00:00:00Z"},
             "live": {"lane": "rules", "rest_risk": 40.0}, "entry": {"price_after_fee": -110}}

ex.POSITIONS_BLOCK.update(venues=None, why="")
ck("not read this run -> fail closed", "not read this run" in ex.positions_block_why(), True)
lo = ex.live_order(take)
ck("take refused when positions were never read", (lo.get("status"), lo.get("untransmitted")), ("refused", True))
for name, r in (("resting bid / re-post", rest), ("partial-fill remainder", remainder)):
    rb = ex.rest_bid(r)
    ck(f"{name} refused when positions were never read", (rb.get("status"), "positions" in rb.get("reason", "")),
       ("refused", True))

ex.POSITIONS_BLOCK.update(venues=["Novig"], why="Novig: HTTP 451")
ck("Novig blind names Novig", "Novig" in ex.positions_block_why(), True)
ck("take refused on ANY venue (Kalshi take while Novig is blind)", ex.live_order(take).get("status"), "refused")
ck("resting bid refused while Novig is blind", ex.rest_bid(rest).get("status"), "refused")
ck("remainder refused while Novig is blind", ex.rest_bid(remainder).get("status"), "refused")

ex.POSITIONS_BLOCK.update(venues=[], why="")
ck("every venue read -> no block", ex.positions_block_why(), "")

src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "executor.py")).read()
ck("the run's verdict is stored where blind is computed",
   'POSITIONS_BLOCK["venues"] = list(blind)' in src, True)
i = src.index("def pmus_rest_sweep(")
j = src.index("\ndef ", i + 10)
ck("cancels (pmus_rest_sweep) are not gated by the block", "positions_block_why" in src[i:j], False)
ck("live_order checks the block", "positions_block_why()" in src[src.index("def live_order(r):"):src.index("def live_order(r):") + 3000], True)
ck("rest_bid checks the block", "positions_block_why()" in src[src.index("def rest_bid(r):"):src.index("def rest_bid(r):") + 3000], True)
print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)

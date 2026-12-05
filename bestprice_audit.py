#!/usr/bin/env python3
"""BEST-PRICE AUDIT (Dec 5, 2026; Peter's ruling via Muse: "best price governs on every play, no exceptions.
Verify against this weekend's fills and report any fill that did not take the best available equivalent price,
with the reason.")

WHAT IT CHECKS. Every live fill in the registry window is re-examined against what the executor itself recorded at
decision time:
  * route        - the venue the order went to and why (trigger-venue-first, best price, or no live venue).
  * live_notes   - every live venue's own price and line at that moment, after that venue's fees, which is the
                   comparison the gate actually made (equivalent prices across lines, not raw cents).
  * fill_*       - where it ended up, at what after-fee price, on what line.
A fill is FLAGGED when a different live venue's recorded equivalent after-fee price was BETTER than the one taken by
more than TOL cents, and the reason given for not taking it is printed beside it.

WHY THE REASON MATTERS AS MUCH AS THE GAP. A better headline price is not always takeable: the venue may have had no
depth, the line may have been outside the lane's bet-only-at floor, the account may already hold that side, or the
venue may not be in EXEC_LIVE_BOOKS. Those are the executor working as designed, and they are reported separately
from a genuine miss, which is a better price that was available and simply not taken.

Reads the Gmail registry (the bot's own 'Bets LIVE:' ledger rows - the one Gmail exception Peter allows for this).
Counts, cents and venue names only: no stakes, no balances, no keys.
"""
import json
import os
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone

import executor as ex

TOL = float(os.environ.get("BP_TOL_CENTS", "") or "1.0")   # ignore ties and rounding
DAYS = int(os.environ.get("BP_DAYS", "") or "3")


def am_diff(a, b):
    """b minus a in cents of American odds, positive when b is the better price for us."""
    try:
        return float(b) - float(a)
    except Exception:
        return None


def main():
    M = ex.imap_open()
    try:
        rows = ex.registry_rows(M, days=DAYS) if hasattr(ex, "registry_rows") else None
        if rows is None:
            ex.bot_orders(M, days=DAYS)          # populates LEDGER_ROWS as a side effect
            rows = list(ex.LEDGER_ROWS)
    finally:
        try:
            ex.imap_close(M)
        except Exception:
            pass
    print(f"ledger rows in the last {DAYS} days: {len(rows)}")
    live = [r for r in rows if isinstance(r, dict) and r.get("live") and r.get("fill_price_after_fee") is not None]
    print(f"live fills: {len(live)}")
    if not live:
        print("no live fills in the window - nothing to audit")
        return
    flagged, explained, clean = [], [], 0
    for r in live:
        took_book, took_am = r.get("fill_book") or r.get("live_book"), r.get("fill_price_after_fee")
        notes = r.get("live_notes") or r.get("lvs_notes") or []
        best, best_book, why = None, None, None
        for n in notes if isinstance(notes, list) else []:
            if not isinstance(n, dict):
                continue
            b, am = n.get("book"), n.get("am_after_fee")
            if am is None or b == took_book:
                continue
            d = am_diff(took_am, am)
            if d is not None and d > TOL and (best is None or am > best):
                best, best_book, why = am, b, n.get("legacy") or n.get("why") or n.get("skip")
        if best is None:
            clean += 1
            continue
        line = (f"{r.get('key') or r.get('play_key')} | took {took_book} {took_am} | "
                f"{best_book} showed {best} ({am_diff(took_am, best):+.1f}c better) | reason: {why or 'NONE GIVEN'}")
        (explained if why else flagged).append(line)
    print(f"\ntook the best recorded equivalent price: {clean} of {len(live)}")
    print(f"better price elsewhere WITH a recorded reason: {len(explained)}")
    for l in explained[:25]:
        print("  " + l)
    print(f"\nbetter price elsewhere with NO reason recorded (genuine misses): {len(flagged)}")
    for l in flagged[:25]:
        print("  MISS " + l)
    if not flagged:
        print("  none")
    rc = Counter((r.get("route") or {}).get("rule") if isinstance(r.get("route"), dict) else None for r in live)
    print("\nrouting rule applied: " + ", ".join(f"{k or 'not recorded'} {v}" for k, v in rc.most_common()))


if __name__ == "__main__":
    main()

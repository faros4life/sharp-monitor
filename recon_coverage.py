#!/usr/bin/env python3
"""COVERAGE RECONCILIATION (Dec 22, Peter: "Finish the missing bot-order reconciliation"; Muse: bot-fill ledger 26 Lane 1
/ 17 Board V4 vs tracker CSV 51 Lane 1 automated / 25 Board V4). READ-ONLY.

Every tracker row the tracker labels LANE 1 or BOARD V4 is put in exactly one bucket:
  COUNTED      - joined to a confirmed bot fill in the bot ledger inside the report window (start Nov 12)
  BEFORE_START - the bet predates the report window (live_ledger.START_UTC, Nov 12 00:00 ET)
  NO_FILL      - the bot order exists but the ledger has no confirmed fill (excluded by the live accounting)
  UNRESOLVED   - a manual-looking tracker row on the same play as a bot order (counts for nobody by design)
  NO_BOT_ORDER - no bot order row in the ledger for that play at all
Public log: counts only. Row detail (date, game, bet, bucket - no stakes, no dollars) goes to novig-runner
muse_transfers/coverage_recon.json for Muse."""
import json
import sys
from collections import Counter, defaultdict

import live_ledger as ll


def lane_of(b):
    s = " ".join(str(b.get(k) or "") for k in ("lane", "lane_display", "strategy", "tag")).upper()
    return "LANE 1" if ("LANE 1" in s or "PHASE 1" in s or s.strip() in ("RULES", "RULE")) else "BOARD V4" if "BOARD" in s else None


def main():
    src = ll.load()
    if src is None:
        print("tracker / ledger not readable (TRACKER_PASSPHRASE) - nothing reconciled")
        return 1
    L, B, C = src
    feed = ll.feed_alerts()
    acct = ll.account(L, B, C, feed)
    early = ll.account(L, B, C, feed, start="2026-10-01T00:00:00Z")
    print("tracker row fields (names only):", sorted({k for b in list(B.values())[:200] for k in b})[:60])
    print("tracker lane values:", Counter(str(b.get("lane")) for b in B.values()).most_common(15))
    idx = defaultdict(dict)
    for name, a in (("now", acct), ("early", early)):
        for p in a["plays"]:
            for i in p.get("rows") or []:
                idx[name][i] = ("COUNTED", p["lane"])
        for u in a["unresolved"]:
            for i in u.get("rows") or []:
                idx[name].setdefault(i, ("UNRESOLVED", u.get("lane")))
    excl_keys = {(e["key"], e.get("lane")) for e in acct["excluded"]}
    rows, cnt = [], Counter()
    for i, b in B.items():
        lane = lane_of(b)
        if lane is None:
            continue
        if i in idx["now"]:
            bucket = idx["now"][i][0]
        elif i in idx["early"] and idx["early"][i][0] == "COUNTED":
            bucket = "BEFORE_START"
        elif str(b.get("first_seen") or b.get("placed_utc") or "") < ll.START_UTC:
            bucket = "BEFORE_START"
        elif any(ll.strip_key(b.get("key")) == k for k, _ in excl_keys) if b.get("key") else False:
            bucket = "NO_FILL"
        else:
            bucket = "NO_BOT_ORDER"
        cnt[(lane, bucket)] += 1
        rows.append({"tracker_row": i, "lane": lane, "bucket": bucket, "first_seen": b.get("first_seen"),
                     "game": b.get("game"), "bet": b.get("bet") or b.get("selection") or b.get("side"),
                     "source": b.get("source"), "lane_src": b.get("lane_src"), "status": b.get("status") or b.get("result")})
    for lane in ("LANE 1", "BOARD V4"):
        tot = sum(v for (l, _), v in cnt.items() if l == lane)
        print(f"{lane}: tracker rows {tot} | " + ", ".join(f"{bk} {cnt[(lane, bk)]}" for bk in
              ("COUNTED", "BEFORE_START", "NO_FILL", "UNRESOLVED", "NO_BOT_ORDER")))
    print("ledger plays (report window):", Counter(p["lane"] for p in acct["plays"]))
    import registry
    ok = registry.put_json("muse_transfers/coverage_recon.json",
                           {"spec": __doc__, "counts": {f"{l}|{b}": v for (l, b), v in cnt.items()}, "rows": rows},
                           message="coverage reconciliation")
    print("drop-box write:", "ok" if ok else "FAILED")
    return 0


if __name__ == "__main__":
    sys.exit(main())

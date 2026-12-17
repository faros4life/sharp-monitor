#!/usr/bin/env python3
"""Dec 17 (Peter): Novig tracker rows (nv|market|outcome, no order id) are attributed to a bot lane ONLY through Novig's
own fill record naming the outcome and the bot's clientId (E2). App-placed fills (no clientId) or fills from another
order on the same outcome leave the row unattributed - never guessed. Pure: synthetic ledger, no network."""
import sys

import live_ledger as ll

OK, BAD = [], []


def ck(n, g, w):
    (OK if g == w else BAD).append(n)
    print(("  ok   " if g == w else "  FAIL ") + f"{n}: got {g!r} want {w!r}")


T = "2026-12-01T00:10:00Z"


def ledger(cid="cid-1", key="rules|NBA|Toronto Raptors @ Houston Rockets|total|UNDER", src="rules"):
    return {"events": [
        {"kind": "order", "id": "o1", "seen_utc": T, "data": {"key": key, "decided_utc": T, "source": src,
                                                             "live_order": {"order_id": "nv-order-9", "client_id": cid,
                                                                            "book": "novig", "avg_price": 0.52}}},
        {"kind": "fill", "id": cid, "seen_utc": T, "data": {"client_id": cid, "state": "FILLED", "filled_qty": 100,
                                                           "avg_price": 0.52}}]}


# a tracker row on a DIFFERENT game name dialect so E3 (game match) cannot be what attributes it
row = {"source": "bot", "book": "Novig", "game": "TOR vs HOU", "bet": "Under 215.5", "first_seen": T,
       "game_start": "2026-12-01T01:00:00Z", "league": "NBA", "result": "W", "price": -108}
B = {"nv|mkt-1|out-1": row}

a = ll.account(ledger(), B, {}, None, start="2026-11-12T05:00:00Z", nv_fills={"out-1": {"cid-1"}})
lanes = ll.lane_of_rows(a)
ck("fill record with the play's own clientId attributes the row", lanes.get("nv|mkt-1|out-1"), "LANE 1")
ck("...with the E2 evidence label", next(p["evidence"] for p in a["plays"] if "nv|mkt-1|out-1" in p["rows"]),
   "E2 Novig fill clientId")

a = ll.account(ledger(), B, {}, None, start="2026-11-12T05:00:00Z", nv_fills={"out-1": {"cid-1", ""}})
ck("an app-placed fill on the same outcome (no clientId) -> not attributed", ll.lane_of_rows(a).get("nv|mkt-1|out-1"), None)
a = ll.account(ledger(), B, {}, None, start="2026-11-12T05:00:00Z", nv_fills={"out-1": {"cid-1", "cid-other"}})
ck("another order's fill on the same outcome -> not attributed", ll.lane_of_rows(a).get("nv|mkt-1|out-1"), None)
a = ll.account(ledger(), B, {}, None, start="2026-11-12T05:00:00Z", nv_fills={})
ck("no fill record -> not attributed (no guessing)", ll.lane_of_rows(a).get("nv|mkt-1|out-1"), None)
a = ll.account(ledger(cid="cid-2", key="bm1|NFL|A @ B|total|OVER", src="bm1"), {"nv|m|out-9": dict(row, game="X vs Y")},
               {}, None, start="2026-11-12T05:00:00Z", nv_fills={"out-9": {"cid-2"}})
ck("BM1 order attributed to BM1 through its clientId", ll.lane_of_rows(a).get("nv|m|out-9"), "BM1")
# the production shape (measured Dec 17): the fill's clientId is the leg's ORDER_ID, the leg has another client_id
a = ll.account(ledger(cid="cid-x"), B, {}, None, start="2026-11-12T05:00:00Z", nv_fills={"out-1": {"nv-order-9"}})
ck("fill clientId equal to the leg's order_id attributes the row", ll.lane_of_rows(a).get("nv|mkt-1|out-1"), "LANE 1")
# a play split across venues: its ProphetX leg matched by order id (E1) AND its Novig leg by fill clientId (E2)
L2 = ledger(cid="cid-x")
L2["events"][0]["data"]["live_more"] = [{"order_id": "px-77", "book": "prophetx", "filled_stake": 50, "avg_price": -110}]
B2 = {"nv|mkt-1|out-1": row, "px|1|2": dict(row, book="ProphetX", order_ref="px-77")}
a = ll.account(L2, B2, {}, None, start="2026-11-12T05:00:00Z", nv_fills={"out-1": {"nv-order-9"}})
pl = next(p for p in a["plays"] if "px|1|2" in p["rows"])
ck("split play keeps BOTH venue rows (E1 + E2)", sorted(pl["rows"]), ["nv|mkt-1|out-1", "px|1|2"])
ck("...labelled with both evidences", pl["evidence"], "E1 order-id + E2 Novig fill clientId")
ck("novig_outcome parses nv rows only", (ll.novig_outcome("nv|m|o"), ll.novig_outcome("px|1|2")), ("o", None))
print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)

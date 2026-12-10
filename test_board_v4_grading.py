"""Dec 10: the Board V4 record uses the exact live rule - 15-minute persistence and executable after-fee prices,
Polymarket Global confirm-only (priced at the executable venue that had the line, else out of the record)."""
import sys
import last50_report as L
import executor as ex

OK, BAD = [], []
def ok(n, c): (OK if c else BAD).append(n); print(("ok   " if c else "FAIL ") + n)

base = {"line": 220.5, "price": 0.5, "price_american": -100, "market": "total", "side": "UNDER"}
k = dict(base, book="kalshi")
am, v = L.board_exec_price(k, ex)
ok("Kalshi trigger: graded at Kalshi's own AFTER-FEE alert price (worse than the raw -100)", v == "kalshi" and am < -100)
pg = dict(base, book="polymarket", depth_by_book={"novig": {"price": 0.49, "label": "Under 220.5 (220.5)"}})
am, v = L.board_exec_price(pg, ex)
ok("Polymarket Global trigger: routed to Novig at Novig's price (no fee) when it is at or better than the floor",
   v == "novig" and am > -100)
pg2 = dict(base, book="polymarket", depth_by_book={"novig": {"price": 0.55, "label": "Under 220.5 (220.5)"}})
ok("Global trigger with no executable venue at the floor: out of the record", L.board_exec_price(pg2, ex) is None)
pg3 = dict(base, book="polymarket", depth_by_book={"novig": {"price": 0.45, "label": "Under 221.5 (221.5)"}})
ok("Global trigger: a better price on a DIFFERENT line does not count", L.board_exec_price(pg3, ex) is None)
ok("Global is never the executing venue", L.board_exec_price(dict(base, book="polymarket", depth_by_book={
    "polymarket": {"price": 0.40, "label": "Under 220.5"}}), ex) is None)
print(f"\n{len(OK)} passed, {len(BAD)} failed"); sys.exit(1 if BAD else 0)

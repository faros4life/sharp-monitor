#!/usr/bin/env python3
"""Dec 7: the DOGS kill bar reads the Novig runner's 'refused before submission' record as a zero fill. Offline."""
import sys
from datetime import datetime, timedelta, timezone
import executor as ex
import registry

OK, BAD = [], []


def ck(name, got, want=True):
    (OK if got == want else BAD).append(name)
    print(("  ok   " if got == want else "  FAIL ") + name + ("" if got == want else f": got {got!r} want {want!r}"))


now = datetime(2026, 12, 8, 3, 30, tzinfo=timezone.utc)
CID = "0801d4d2-4eb5-4005-8ae4-2732137cd088"
buf = {"key": "NCAAF|Buffalo vs Akron: Spread|side|Buffalo", "live": True, "alert_line": -7.5, "start_utc": "2026-11-27T17:01:00Z",
       "live_px_price_after_fee": 104,
       # as stored in production: both legs Novig, order_id = the runner's uuid, client_id = the cloud's own 16-hex id
       "live_order": {"status": "placed", "book": "novig", "client_id": "0801d4d24eb54005", "order_id": CID},
       "live_more": [{"status": "placed", "book": "novig", "order_id": CID}]}
won = {"key": "NFL|Las Vegas Raiders @ Cleveland Browns|side|Las Vegas Raiders", "live": True, "alert_line": 5.5,
       "start_utc": "2026-11-30T01:20:00Z", "live_px_price_after_fee": 106,
       "live_order": {"status": "placed", "client_id": "e2a695c8", "filled_stake": 299.73}}
res = {("NCAAF|Buffalo vs Akron: Spread|side|Buffalo", "spread"): "W",
       ("NFL|Las Vegas Raiders @ Cleveland Browns|side|Las Vegas Raiders", "spread"): "W"}
st = ex.dogs_kill_eval([buf, won], set(), res, now, now)
ck("BEFORE: the never-sent Buffalo order blocks the lane", (st["blocked"], st["overdue"]), (True, 1))
st = ex.dogs_kill_eval([buf, won], set(), res, now, now, {CID})
ck("AFTER: with the runner's 'not submitted' record it is a zero fill - lane open", (st["blocked"], st["n"]), (False, 1))
ck("...and it is not counted as a graded bot fill (it never filled)", st["units"], 1.06)
st = ex.dogs_kill_eval([buf, won], set(), res, now, now, {"some-other-id"})
ck("a record for another order changes nothing - still blocked", st["blocked"], True)
kal = dict(buf, live_order={"status": "placed", "book": "kalshi", "client_id": "k1", "order_id": CID}, live_more=[])
ck("an order id match counts only on a Novig leg (a Kalshi id is never read as the runner's)",
   ex.dogs_kill_eval([kal, won], set(), res, now, now, {CID})["blocked"], True)

snap = {"orders": [
    {"client_id": CID, "status": "refused", "fill_read": True, "fill_read_src": "not submitted", "filled_qty": 0},
    {"client_id": "a", "status": "refused", "fill_read": True, "fill_read_src": "venue", "filled_qty": 0},
    {"client_id": "b", "status": "refused", "fill_read": False, "fill_read_src": "not submitted", "filled_qty": 0},
    {"client_id": "c", "status": "error", "fill_read": True, "fill_read_src": "not submitted", "filled_qty": 0},
    {"client_id": "d", "status": "refused", "fill_read": True, "fill_read_src": "not submitted", "filled_qty": 100}]}
registry.read_json = lambda path, timeout=15: (snap, None)
ck("only 'refused + read back + not submitted + zero filled' counts", ex.novig_not_sent_ids(), {CID})
registry.read_json = lambda path, timeout=15: (None, "http 500")
ck("snapshot unreadable: nothing counts (kill bar fails closed as before)", ex.novig_not_sent_ids(), set())
def boom(path, timeout=15):
    raise RuntimeError("x")
registry.read_json = boom
ck("snapshot read raises: nothing counts", ex.novig_not_sent_ids(), set())
print(f"\n{len(OK)} passed, {len(BAD)} failed")
sys.exit(1 if BAD else 0)

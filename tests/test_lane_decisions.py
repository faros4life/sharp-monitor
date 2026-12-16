"""Dec 16: Lane 1 / Board V4 / 12K / HR1 no-silent-no-plays. The executor records an outcome for every play it evaluates
(one write per run); the checker flags a qualifying trigger whose game started with no order and no outcome."""
import os, sys
from datetime import datetime, timedelta, timezone
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import executor as ex
import lane_decision_check as C

K = ex.lane_decision_kind
assert K({"verdict": "WOULD PLACE", "live": {"go": True, "order": {"status": "placed", "order_id": "o1"}}})[0] == "placed"
assert K({"verdict": "WOULD PLACE", "live": {"go": True, "order": {"status": "dry"}, "rest": {"status": "placed"}}})[0] == "rested"
assert K({"verdict": "WOULD PLACE", "live": {"go": True, "order": {"status": "refused", "reason": "stop"}}}) == ("refused", "refused: stop")
assert K({"verdict": "SKIP", "reason": "late"}) == ("skip", "late")
assert K({"verdict": "WOULD PLACE", "live": {"go": False, "why": ["no book"]}}) == ("not_live", "no book")

class Reg:
    def __init__(s): s.doc = None
    def enabled(s): return True
    def read_json(s, path): return (s.doc, None) if s.doc else (None, "http 404")
    def put_json(s, path, obj, msg): s.doc = obj; return True
R = Reg(); ex.registry = R
res = [{"play": {"source": "rules", "alert_utc": "2026-12-16T15:00:00Z", "game": "A @ B", "bet": "Under 218.5 (-110)",
                 "start_utc": "2026-12-17T00:00:00Z"}, "verdict": "SKIP", "reason": "late"},
       {"play": {"source": "bm1", "alert_utc": "x", "game": "C @ D", "bet": "y"}, "verdict": "SKIP", "reason": "z"}]
assert ex.lane_decisions_record(res)
items = R.doc["items"]
assert len(items) == 1 and list(items.values())[0]["kind"] == "skip", items   # BM1 keeps its own file

now = datetime(2026, 12, 17, 2, tzinfo=timezone.utc)
since = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)
trigs = [("rules", "2026-12-16T15:00:00Z", "A @ B", "Under", "2026-12-17T00:00:00Z"),          # has a decision
         ("rules", "2026-12-16T16:00:00Z", "E @ F", "Over", "2026-12-17T00:00:00Z"),           # nothing -> unexplained
         ("board", "2026-12-16T16:00:00Z", "G @ H", None, "2026-12-17T00:00:00Z"),             # order on record
         ("rules", "2026-12-16T17:00:00Z", "I @ J", "Over", "2026-12-17T01:50:00Z"),           # inside the grace: not judged
         ("rules", "2026-12-16T10:00:00Z", "K @ L", "Over", "2026-12-17T00:00:00Z"),           # before logging began
         ("hr1", "2026-12-16T16:00:00Z", "M @ N", "Under", "2026-12-17T00:00:00Z", {"hr1_pushed": True}),
         ("hr1", "2026-12-16T16:05:00Z", "O @ P", "Under", "2026-12-17T00:00:00Z", {})]                # HR1 silent
bad, judged = C.unexplained(trigs, items, ['{"game": "g @ h"}'], now, since)
assert judged == 5 and sorted(b["game"] for b in bad) == ["E @ F", "O @ P"], (judged, bad)
print("test_lane_decisions: OK")
# pregame: alerted 20 min ago, game in 2 h, nothing recorded -> missed; one with a decision -> fine; 5-min-old -> not yet
now2 = datetime(2026, 12, 16, 22, tzinfo=timezone.utc)
pt = [("rules", "2026-12-16T21:40:00Z", "Q @ R", "Over", "2026-12-17T00:00:00Z"),
      ("rules", "2026-12-16T15:00:00Z", "A @ B", "Under", "2026-12-17T00:00:00Z"),
      ("board", "2026-12-16T21:55:00Z", "S @ T", None, "2026-12-17T00:00:00Z"),
      ("rules", "2026-12-16T20:00:00Z", "U @ V", "Over", "2026-12-16T21:00:00Z")]   # already started: the 2-hourly audit's job
m = C.pregame_missed(pt, items, [], now2, since)
assert [b["game"] for b in m] == ["Q @ R"] and m[0]["start_utc"] == "2026-12-17T00:00:00Z", m
import feed_watch as FW
t_, b_ = FW.warn_text("MISSED:rules|2026-12-16T21:40:00Z|Q @ R", "Q @ R | Over", now2)
assert t_ == "MISSED TRIGGER: LANE 1" and "Q @ R" in b_
print("test_lane_decisions pregame: OK")

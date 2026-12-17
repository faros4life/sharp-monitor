"""Dec 17 (Peter): every 12K version and sport reported apart; legacy losses never pooled with the live strategy."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import live_ledger as ll
assert ll.k12_label("NFL", "2026-11-29T05:00:00Z") == "12K v1 NFL"
assert ll.k12_label("NFL", "2026-12-12T18:00:00Z") == "12K v2 NFL"
assert ll.k12_label("NFL", "2026-12-17T15:30:00Z") == "12K v3 NFL"
assert ll.k12_label("NHL", "2026-12-15T15:30:00Z") == "12K v2 NHL"
assert ll.report_lane({"lane": "12K", "key": "NHL|A @ B|side|A", "t": "2026-12-15T00:00:00Z"}) == "12K v2 NHL"
assert ll.report_lane({"lane": "LANE 1", "key": "NBA|A @ B|total|Under", "t": "2026-12-15T00:00:00Z"}) == "LANE 1"
acct = {"plays": [{"lane": "12K", "key": "NHL|A @ B|side|A", "t": "2026-12-15T00:00:00Z", "rows": ["r1"]}]}
assert ll.lane_of_rows(acct) == {"r1": "12K"}, "tracker tagging keeps the lane key"
assert ll.report_lane_of_rows(acct) == {"r1": "12K v2 NHL"}
print("test_k12_report_split: OK")

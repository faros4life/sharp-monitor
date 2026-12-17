#!/usr/bin/env python3
"""Dec 17: a gated job (lane-decision-check: cron every 2 h, gate passes every 5 min) is judged on its schedule, not on
a gap learned from gate passes - the false 'NOT RUNNING ... normal longest gap 0.1 h' at 4:57 PM ET."""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import workflow_watch as ww

NOW = datetime(2026, 12, 17, 22, 0, tzinfo=timezone.utc)
Z = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")
meta = {"lane-decision-check.yml": (3, True, 20)}


def run(h, ev="schedule"):
    t = NOW - timedelta(hours=h)
    return {"id": int(h * 1000), "created_at": Z(t), "run_started_at": Z(t), "updated_at": Z(t), "status": "completed",
            "conclusion": "success", "event": ev}


ok = lambda r: not any(k.startswith("WF_STALE") for k in r)
r1 = ww.evaluate(NOW, "o/sharp-monitor", {"lane-decision-check.yml": [run(1.05), run(3.05), run(5.05), run(7.05)]}, meta)
assert ok(r1), f"last real run 1 h ago on a 2 h cron must not alarm: {r1}"
r2 = ww.evaluate(NOW, "o/sharp-monitor", {"lane-decision-check.yml": [run(1.05)]}, meta)
assert ok(r2), f"one recent real run is enough to judge a gated job: {r2}"
r3 = ww.evaluate(NOW, "o/sharp-monitor", {"lane-decision-check.yml": [run(3.6), run(5.6), run(7.6), run(9.6)]}, meta)
assert not ok(r3), f"no real run for 3.6 h on a 2 h cron must alarm: {r3}"
print("test_workflow_watch_gated: OK")

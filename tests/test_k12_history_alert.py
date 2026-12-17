"""Dec 17: 12K v3 ranking history - the executor reports it every run and lane health fails the lane when it is short,
refuses triggers, or drops sharply between runs."""
import os, sys
from datetime import datetime, timezone
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import lane_health as lh

now = datetime(2026, 12, 17, 16, 0, tzinfo=timezone.utc)
def log(n, short):
    return (f"  k12_plays                               0.3s    4.5%  x1\n"
            f"  12K v3 history: {n} NFL first prints; {short} trigger(s) refused for short history\n")
def causes(new, old):
    ev = {"exec_logs": [new, old], "exec_last_utc": "2026-12-17T15:58:00Z"}
    return [c for c in lh.exec_causes("12K", ev, now) if c.get("code") == "k12 history"]
assert causes(log(108, 0), log(107, 0)) == []
assert causes(log(108, 1), log(107, 0)), "a refusal for short history fails the lane"
assert causes(log(5, 0), log(5, 0)), "history below the minimum fails the lane"
assert causes(log(40, 0), log(108, 0)), "history vanishing between runs fails the lane"
assert causes("no history line", log(108, 0)) == []     # an older executor without the line raises nothing new
src = open(os.path.join(os.path.dirname(__file__), "..", "executor.py")).read()
assert 'LOG.append(f"12K v3 history: {K12_V3_HIST[0]} NFL first prints; {_short} trigger(s) refused for short history")' in src
print("test_k12_history_alert: OK")

"""Dec 12: the executor-triggered runs of k12v2_pnl skip when the result is fresh, and grade when it is stale."""
import os
from datetime import datetime, timedelta, timezone
import k12v2_pnl as kp


def _run(age_min, min_age="40"):
    stamp = (datetime.now(timezone.utc) - timedelta(minutes=age_min)).strftime("%Y-%m-%dT%H:%M:%SZ")
    calls = []
    kp.registry.read_json = lambda path: (({"updated_utc": stamp}, None) if path == kp.OUT else (None, "boom"))
    kp.registry.load = lambda: calls.append("load") or {}
    os.environ["K12PNL_MIN_AGE_MIN"] = min_age
    try:
        rc = kp.main()
    finally:
        os.environ.pop("K12PNL_MIN_AGE_MIN", None)
    return rc, calls


rc, calls = _run(10)
assert rc == 0 and calls == [], (rc, calls)          # fresh: nothing graded, nothing written
rc, calls = _run(55)
assert calls == ["load"], calls                       # stale: grades (state read then fails closed here: rc 1)
rc, calls = _run(10, min_age="")
assert calls == ["load"], calls                       # the hourly / manual runs always grade
y = open(".github/workflows/k12v2-pnl.yml").read()
assert "workflow_run" in y and "executor-dry-run" in y and "K12PNL_MIN_AGE_MIN" in y
print("ok k12v2_pnl skips when fresh, grades when 40+ min old, always on cron/manual")

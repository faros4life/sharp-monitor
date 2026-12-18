"""Dec 17: the backstop gate runs a daily job only in the 20 minutes after its due time, and only if no scheduled or
dispatched run already started since then."""
import os, sys
from datetime import datetime, timezone
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import backstop_due as B
at = lambda h, m: datetime(2026, 12, 17, h, m, tzinfo=timezone.utc)
run = lambda h, m, ev, c="success", i=0: {"created_at": at(h, m).strftime("%Y-%m-%dT%H:%M:%SZ"), "event": ev, "conclusion": c, "id": i}
assert B.is_due(at(7, 49), (7,), [])
assert not B.is_due(at(7, 39), (7,), []), "before the due time"
assert not B.is_due(at(8, 5), (7,), []), "outside the 20-minute window"
assert not B.is_due(at(7, 49), (7,), [run(7, 41, "schedule")]), "cron already ran"
assert not B.is_due(at(7, 49), (7,), [run(7, 45, "workflow_dispatch")]), "dispatched already"
assert B.is_due(at(7, 49), (7,), [run(6, 0, "schedule"), run(6, 50, "workflow_run")]), "runs before the due time do not block"
# Dec 18: five backstop passes emailed the scorecard five times in 17 minutes
assert not B.is_due(at(7, 49), (7,), [run(7, 44, "workflow_run")]), "an earlier backstop pass in the window blocks"
assert B.is_due(at(7, 49), (7,), [run(7, 44, "workflow_run", "failure")]), "a failed pass does not block a retry"
assert B.is_due(at(7, 49), (7,), [run(7, 44, "workflow_run", "cancelled")]), "a cancelled pass does not block a retry"
assert B.is_due(at(7, 49), (7,), [run(7, 49, "workflow_run", None, 99)], self_id="99"), "the current run never blocks itself"
assert not B.is_due(at(7, 49), (7,), [run(7, 49, "workflow_run", None, 99), run(7, 44, "workflow_run", None, 98)], self_id=99)
print("test_backstop_due: OK")

"""Dec 17: the backstop gate runs a daily job only in the 20 minutes after its due time, and only if no scheduled or
dispatched run already started since then."""
import os, sys
from datetime import datetime, timezone
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import backstop_due as B
at = lambda h, m: datetime(2026, 12, 17, h, m, tzinfo=timezone.utc)
run = lambda h, m, ev: {"created_at": at(h, m).strftime("%Y-%m-%dT%H:%M:%SZ"), "event": ev}
assert B.is_due(at(7, 49), (7,), [])
assert not B.is_due(at(7, 39), (7,), []), "before the due time"
assert not B.is_due(at(8, 5), (7,), []), "outside the 20-minute window"
assert not B.is_due(at(7, 49), (7,), [run(7, 41, "schedule")]), "cron already ran"
assert not B.is_due(at(7, 49), (7,), [run(7, 45, "workflow_dispatch")]), "dispatched already"
assert B.is_due(at(7, 49), (7,), [run(6, 0, "schedule"), run(7, 44, "workflow_run")]), "earlier run / a backstop pass do not block"
print("test_backstop_due: OK")

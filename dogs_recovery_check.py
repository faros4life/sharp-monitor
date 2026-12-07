"""READ-ONLY live check of the Dec 7 DOGS recovery change, against the REAL Gmail ledger and the REAL private store,
before it is deployed. Writes nothing anywhere: every registry write function is replaced by a recorder.

Prints COUNTS and SECONDS only:
  - the record's health right now (days left in each window, fresh or not) and what the keeper would do
  - a full rebuild read of the Gmail ledger with the new batched fetch: emails, rows, tokens, round trips, seconds
  - what Gmail holds that the store does not (rows, tokens) - the evidence for taking Gmail off the critical path
  - held DOGS triggers on file (expected 0 before deployment)"""
import sys
import time
from datetime import datetime, timezone

import registry
import executor as ex

WRITES = []


def _no_write(name):
    def f(*a, **k):
        WRITES.append(name)
        return True
    return f


for fn in ("put_rows", "put_tokens", "invalidate", "invalidate_tokens", "keeper_mark_try", "assert_complete_since",
           "dogs_pending_update", "set_complete_through", "set_tokens_complete"):
    setattr(registry, fn, _no_write(fn))
registry._commit = _no_write("_commit")

now = datetime.now(timezone.utc)
if not registry.enabled():
    print("FAIL: private store not configured in this job")
    sys.exit(1)
h = registry.claims_health(now)
if h is None:
    print("FAIL: private store unreadable")
    sys.exit(1)
for k in ("tokens", "orders"):
    x = h[k]
    print(f"{k:7s} record: valid={x['valid']} fresh={x['fresh']} window through {x['through']} "
          f"({x['days_left']} day(s) left)")
print(f"keeper would: {ex.keeper_need(h, now) or 'nothing (healthy, outside renewal hours)'}")


class Counting:
    def __init__(self):
        self.m, self.fetches = ex._LazyIMAP(), 0

    def uid(self, cmd, *a):
        if cmd == "FETCH":
            self.fetches += 1
        return self.m.uid(cmd, *a)

    def close(self):
        self.m.close()


M = Counting()
t0 = time.time()
try:
    r = ex.gmail_backfill(M, now=now)
finally:
    M.close()
secs = time.time() - t0
print(f"rebuild read: ok={r['ok']} {('(' + r['why'] + ')') if r.get('why') else ''} - {r['emails']} ledger emails, "
      f"{r['rows']} rows, {r['tokens']} tokens, {M.fetches} FETCH round trip(s), {secs:.1f}s")
print(f"in Gmail but NOT in the store: {r['rows_only_in_gmail']} rows, {r['tokens_only_in_gmail']} tokens")
pend = registry.dogs_pending()
print(f"held DOGS triggers on file: {0 if pend is None else len(pend)}")
print(f"store writes attempted by this check (all intercepted, none sent): {len(WRITES)}")
sys.exit(0 if r["ok"] else 1)

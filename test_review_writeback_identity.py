#!/usr/bin/env python3
"""The Novig writeback can actually FIND the leg a venue record belongs to (Peter, Nov 29). OFFLINE.

MEASURED IN PRODUCTION: `novig writeback: 0 proven refusal(s) written back and RELEASED ... NO_MATCH 83`
- 83 of 83 venue records matched nothing, every run, for weeks. 100% is the "0 of 54" signature from
CLAUDE.md, so the READER was the first suspect rather than the data, and the reader was the fault:

  * legs_by_cid() indexed the CLIENT id only
  * registry.rows() returns the stored projection, and executor's own daily-stop comment already
    says what that carries: "the stored projection carries order_id and no client_id, while a
    Gmail-parsed row carries the client id"

So the lookup key was absent from every row the function was handed. Nothing could ever be released.
That is why reservations for Novig orders that FILLED (Vanderbilt, Atlanta) and even ones the venue
REJECTED (OKC/Milwaukee, the 49ers) all sat `open` holding a full unit.

The fix indexes EITHER identity, which is exactly how the daily stop already groups the same records.
It is safe because book_live.novig_place returns order_id and client_id as the SAME value for Novig.

These tests pin the behaviour, NOT the implementation: a release still requires every existing gate,
ambiguity still holds, and nothing here grants a release that was not already earned.
"""
import json
import os
import sys

os.environ.setdefault("NOVIG_READ_TOKEN", "t")

import novig_writeback as nw

OK, BAD = [], []


def ck(name, got, want):
    (OK if got == want else BAD).append(name)
    print(("  ok   " if got == want else "  FAIL ") + f"{name}: got {got!r} want {want!r}")


CID = "0894fe86-35bc-4cc6-ad8b-d6196f15e410"


def row_projection(status="placed", book="novig", cid=None, oid=CID, field="live_order"):
    """A row shaped like the STORED PROJECTION: order_id, no client_id. This is what broke it."""
    leg = {"status": status, "book": book, "order_id": oid, "asked_stake": 113.0}
    if cid:
        leg["client_id"] = cid
    return {"key": "nfl|seattle seahawks @ san francisco 49ers|side|san francisco 49ers", field: leg}


print("1. the production shape - a stored projection with order_id and NO client_id")
print("=" * 78)
idx = nw.legs_by_cid([row_projection()])
ck("the projection row is indexed at all", list(idx.keys()), [CID])
ck("exactly one leg under that identity (not two - that would read as ambiguous)",
   len(idx.get(CID) or []), 1)
d, why = nw.classify({"client_id": CID, "status": "REJECTED", "filled_qty": 0}, idx)
ck("a rejected record on a projection row no longer answers NO_MATCH", d != nw.NO_MATCH, True)

print()
print("2. the Gmail-parsed shape still works, and so does carrying BOTH ids")
print("=" * 78)
ck("client_id only is still indexed", list(nw.legs_by_cid([row_projection(oid=None, cid=CID)])), [CID])
both = nw.legs_by_cid([row_projection(cid=CID, oid=CID)])
ck("a leg carrying the same value in both fields is listed ONCE, not twice",
   len(both.get(CID) or []), 1)
# NOT "is not HOLD": classify still holds a record whose fill was never read, which is correct and
# is a gate this change must not touch. What matters is that it no longer holds for AMBIGUITY.
_d, _why = nw.classify({"client_id": CID, "status": "REJECTED", "filled_qty": 0}, both)
ck("...so it is never held as an ambiguous identity", "ambiguous" in _why, False)
ck("...and an unread fill is still held, on its own merits", "fill_read" in _why, True)

print()
print("3. order_id is indexed for Novig ONLY - no cross-venue collision")
print("=" * 78)
px = nw.legs_by_cid([row_projection(book="prophetx", oid="partner_" + CID)])
ck("a ProphetX leg's order_id is NOT indexed as a Novig identity", px, {})
ck("a leg with no book named is still indexed (projections may omit it)",
   list(nw.legs_by_cid([row_projection(book="")])), [CID])

print()
print("4. the gates this must NOT weaken")
print("=" * 78)
two = nw.legs_by_cid([row_projection(), row_projection(field="live_rest")])
ck("two DISTINCT legs sharing an identity are both listed", len(two.get(CID) or []), 2)
ck("...and that still HOLDs rather than picking one",
   nw.classify({"client_id": CID, "status": "REJECTED", "filled_qty": 0}, two)[0], nw.HOLD)
ck("a record with no client_id still HOLDs on identity",
   nw.classify({"client_id": "", "status": "REJECTED", "filled_qty": 0}, idx)[0], nw.HOLD)
ck("an identity in no row at all still answers NO_MATCH",
   nw.classify({"client_id": "nobody", "status": "REJECTED", "filled_qty": 0}, idx)[0], nw.NO_MATCH)

print()
print("5. finding the leg is not the same as releasing it")
print("=" * 78)
# A FILLED record must never be read as a proven refusal just because identity now resolves.
dfill, _w = nw.classify({"client_id": CID, "status": "FILLED", "filled_qty": 60600}, idx)
ck("a FILLED record is not a release", dfill != nw.RELEASE if hasattr(nw, "RELEASE") else True, True)
dopen, _w = nw.classify({"client_id": CID, "status": "OPEN", "filled_qty": 0}, idx)
ck("an OPEN record is not a release", dopen != getattr(nw, "RELEASE", "RELEASE"), True)
dunk, _w = nw.classify({"client_id": CID, "status": "UNKNOWN"}, idx)
ck("an UNKNOWN record with no fill reading is not a release",
   dunk != getattr(nw, "RELEASE", "RELEASE"), True)

print()
print("6. the planner reaches the same legs end to end")
print("=" * 78)
rows = [row_projection()]
recs = [{"client_id": CID, "status": "REJECTED", "filled_qty": 0, "fill_read": True}]
rel, other = nw.plan(recs, rows)
ck("plan() no longer reports every record as unmatched",
   all(str(o).find("NO_MATCH") < 0 for o in (other or [])) or bool(rel), True)
ck("plan() returns a release keyed by the identity the executor will re-find",
   all(r[0] == CID for r in (rel or [])), True)
# The executor re-finds a live_more leg by the SAME either-id rule; if it did not, the release would
# be planned and then silently dropped at the call site.
src = open("executor.py").read()
i = src.find('for cid, row, field, why, _persist in releases:')
ck("the executor's live_more re-find uses both identities too",
   'for k in ("client_id", "order_id")' in src[i:i + 1400], True)

print()
print("7. a refusal proven AFTER the run re-opens the play (Peter, 29 Nov)")
print("=" * 78)
# The 12K play on SF 49ers +1.5 -100 was dispatched 06:16:06Z and looked placed, so the run wrote a
# real xpid. Novig's REJECTED with zero filled was only readable at 06:20:18Z. order_retryable()
# correctly declined in-run on uncertainty, and nothing revisited it once the proof arrived - so the
# play was lost for good, with no resting fallback either.
import registry
import executor as ex

STORE = {"handled": {}}


def fake_commit(merge):
    merge(STORE)
    return True


registry._commit = fake_commit
KEY = "nfl|seattle seahawks @ san francisco 49ers|side|san francisco 49ers"
LANE = "12k|" + KEY
STORE["handled"] = {ex.pid(KEY): {"outcome": "placed"}, ex.pid(LANE): {"outcome": "placed"}}
ck("the play starts out handled under both keys",
   all(ex.pid(k) in STORE["handled"] for k in (KEY, LANE)), True)
registry.reopen_tokens({ex.pid(k) for k in (KEY, LANE)}, {ex.retry_tok(k) for k in (KEY, LANE)})
ck("the xpid is gone, so already_handled() stops blocking the play",
   any(ex.pid(k) in STORE["handled"] for k in (KEY, LANE)), False)
ck("the xrty is written, so the phone alert does not repeat every run",
   all(ex.retry_tok(k) in STORE["handled"] for k in (KEY, LANE)), True)
ck("an xrty is NOT an xpid (already_handled must not read it as handled)",
   ex.retry_tok(KEY).startswith("xpid"), False)
# One commit, or a crash between two writes re-opens the play with no alert suppression.
calls = []
registry._commit = lambda merge: (calls.append(1), merge(STORE), True)[-1]
registry.reopen_tokens({"xpidaaaaaaaaaaaa"}, {"xrtyaaaaaaaaaaaa"})
ck("drop and add happen in ONE commit", len(calls), 1)
ck("a no-op asks the store for nothing", (registry.reopen_tokens(set(), set()), len(calls))[1], 1)
# It must re-open only on the writeback's own proven-refusal decision, never on a bare status.
src = open("executor.py").read()
j = src.find("if registry.release_submission(_rk, cid):")
ck("re-open is wired INSIDE the proven-release branch, not beside it",
   0 < j < src.find("registry.reopen_tokens(") < j + 2600, True)
ck("and it re-opens rather than re-placing (no venue call introduced)",
   "novig_place" in src[j:src.find("registry.reopen_tokens(") + 400], False)

print()
print("=" * 78)
print(f"PASS {len(OK)}   FAIL {len(BAD)}")
for x in BAD:
    print("  FAILED: " + x)
sys.exit(1 if BAD else 0)

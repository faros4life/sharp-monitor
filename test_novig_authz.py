#!/usr/bin/env python3
"""Novig order authorization cannot be reached by any path (Peter, Nov 12). OFFLINE. NO ORDERS.

The audit found that NOVIG_SNAPSHOT_TOKEN - documented twice in executor-dry-run.yml as
"read-only" - actually reports {admin, maintain, push, triage, pull} on the runner repo, and sat in
ten workflows of a public repo, nine of which only read one snapshot file. Each therefore carried a
live-order dispatch capability. novig-dispatch-check.yml made that concrete by POSTing runner
inputs itself, skipping novig_place() and every check inside it.

This proves the close, in-process, without any network call: read and dispatch credentials are
separate, dispatch has no fallback to the read credential, novig_place() fails closed when the
narrow credential is absent, and no workflow or module reaches the runner except through
novig_place(). The urlopen used by the real dispatch is replaced with a tripwire that FAILS the
test if it is ever reached, so a regression cannot pass quietly.
"""
import glob
import inspect
import os
import re
import sys
import urllib.request

import book_live as b

OK, BAD = [], []


def ck(name, got, want):
    (OK if got == want else BAD).append(name)
    print(("  ok   " if got == want else "  FAIL ") + f"{name}: got {got!r} want {want!r}")


# Any real HTTP from here is itself the defect.
REACHED = []
urllib.request.urlopen = lambda *a, **k: (REACHED.append(getattr(a[0], "full_url", a[0])),
                                          (_ for _ in ()).throw(AssertionError("network reached")))[1]

print("1. the two credentials are separate, and dispatch has NO fallback")
print("=" * 78)
for k in ("NOVIG_READ_TOKEN", "NOVIG_SNAPSHOT_TOKEN", "NOVIG_DISPATCH_TOKEN"):
    os.environ.pop(k, None)
os.environ["NOVIG_SNAPSHOT_TOKEN"] = "broad-token"
ck("read falls back to the broad token during migration", b._read_token(), "broad-token")
ck("the broad token is NOT a dispatch credential", b._dispatch_token(), "")
os.environ["NOVIG_READ_TOKEN"] = "narrow-read"
ck("the narrow read token is preferred once present", b._read_token(), "narrow-read")
ck("a read token is still never a dispatch credential", b._dispatch_token(), "")
os.environ["NOVIG_DISPATCH_TOKEN"] = "narrow-dispatch"
ck("the dispatch credential is its own secret", b._dispatch_token(), "narrow-dispatch")
ck("reads do not silently use the dispatch credential", b._read_token(), "narrow-read")
src = inspect.getsource(b._dispatch_token)
ck("_dispatch_token names no other secret", "SNAPSHOT" not in src and "READ_TOKEN" not in src, True)

print()
print("2. novig_place() fails closed, and reaches no network while it does")
print("=" * 78)
os.environ.pop("NOVIG_DISPATCH_TOKEN", None)
b.NOVIG_SUBMIT = True          # lift ONLY the submit hold, to test the layer underneath it
# preflight() reads live positions and the STOP switch, so offline it refuses first and would hide
# the credential check behind it. Stubbed to PASS so the dispatch-credential layer is the one
# actually exercised here - the point is that it refuses even when everything above it agrees.
_real_preflight = b.preflight
b.preflight = lambda book, risk: (True, "")
REACHED.clear()
res = b.novig_place("00000000-0000-0000-0000-000000000000", 0.54, 100, "test", None, "TEST")
ck("refused with no dispatch credential", res.get("status"), "refused")
ck("the reason names the narrow credential", "NOVIG_DISPATCH_TOKEN" in str(res.get("reason")), True)
ck("nothing was sent to the runner", bool(res.get("sent_to_runner")), False)
ck("no network was reached", REACHED, [])

b.preflight = _real_preflight
b.NOVIG_SUBMIT = False         # the normal state: the submit hold refuses first
REACHED.clear()
res = b.novig_place("00000000-0000-0000-0000-000000000000", 0.54, 100, "test", None, "TEST")
ck("refused by the submit hold when off", res.get("status"), "refused")
ck("the hold is the stated reason", "EXEC_NOVIG_SUBMIT" in str(res.get("reason")), True)
ck("still no network", REACHED, [])
ck("no order id on a refusal", res.get("order_id"), None)

print()
print("3. the submit hold is the FIRST branch, so nothing runs ahead of it")
print("=" * 78)
psrc = inspect.getsource(b.novig_place)
body = psrc.split('"""', 2)[-1]
i_hold, i_pre = body.find("if not NOVIG_SUBMIT"), body.find("preflight(")
i_disp = body.find("_dispatch_token()")
i_post = body.find("_gh(")
ck("the hold precedes preflight", 0 <= i_hold < i_pre, True)
ck("the hold precedes the dispatch-credential check", 0 <= i_hold < i_disp, True)
ck("every check precedes the POST", max(i_hold, i_pre, i_disp) < i_post, True)

print()
print("4. NO path reaches the runner except through novig_place()")
print("=" * 78)
pat = re.compile(r"actions/workflows/[^\s\"']*/dispatches|NV_WORKFLOW")
offenders = []
for f in sorted(glob.glob("*.py") + glob.glob(".github/workflows/*.yml")):
    if f.endswith("book_live.py") or f.endswith("test_novig_authz.py"):
        continue
    t = open(f).read()
    if pat.search(t) and "novig_place" not in t:
        offenders.append(f)
ck("no module or workflow builds its own runner dispatch", offenders, [])
chk = open(".github/workflows/novig-dispatch-check.yml").read()
ck("the dispatch-check goes through novig_place", "novig_place(" in chk, True)
ck("the dispatch-check no longer POSTs a dispatch itself", "/dispatches" in chk, False)
ck("the dispatch-check pins the submit hold off", 'EXEC_NOVIG_SUBMIT: "off"' in chk, True)
ck("the dispatch-check binds no dispatch credential in env",
   bool(re.search(r"^\s*NOVIG_DISPATCH_TOKEN:", chk, re.M)), False)
ck("the dispatch-check asserts the refusal", 'status") == "refused"' in chk, True)

print()
print("5. the credential migration is staged everywhere the broad token appears")
print("=" * 78)
missing = [f.split("/")[-1] for f in sorted(glob.glob(".github/workflows/*.yml"))
           if "NOVIG_SNAPSHOT_TOKEN:" in open(f).read() and "NOVIG_READ_TOKEN:" not in open(f).read()]
ck("every workflow holding the broad token also offers the narrow one", missing, [])
# Nov 13: this asserted "no workflow yet carries a dispatch credential", which was the right
# invariant while Novig was off. Peter created NOVIG_DISPATCH_TOKEN on Nov 12, so the assertion
# became permanently red - and a permanently red safety test is one people learn to ignore.
#
# It now asserts the invariant that actually matters: the credential carrying actions:write on
# novig-runner - the one that can trigger an order - appears ONLY where it is needed. This caught
# a real regression immediately: I had bound it into board-page.yml, a job whose only purpose is
# building a web page, just so the health row could take bool() of it. Removed; that row reads
# both values off the executor's own run log instead.
#
# Keep this list minimal. Adding a name here should require justifying why that job needs a
# credential that can place money.
DISPATCH_ALLOWED = {
    "executor-dry-run.yml",        # places orders
    "misprice-live.yml",           # Dec 24: the MISPRICE bot - orders only through book_live.novig_place
    "novig-credential-check.yml",  # validates the credential read-only (one GET, never dispatches)
    "positions-probe.yml",         # manual-only runner probe; OVER-SCOPED - it needs actions:READ
                                   # on novig-runner and this is the only token that grants it
                                   # today. Narrow it once NOVIG_READ_TOKEN covers the runner.
}
disp = {f.split("/")[-1] for f in sorted(glob.glob(".github/workflows/*.yml"))
        if re.search(r"^\s*NOVIG_DISPATCH_TOKEN:", open(f).read(), re.M)}
ck("the dispatch credential appears only where it is needed", sorted(disp - DISPATCH_ALLOWED), [])
ck("the executor still carries it (orders would otherwise fail closed)",
   "executor-dry-run.yml" in disp, True)

print()
print("6. the migration is FINISHED in code: one read helper, one dispatch credential")
print("=" * 78)
# Nov 28 (Peter). NOVIG_SNAPSHOT_TOKEN answered HTTP 401 on the runner repo while NOVIG_READ_TOKEN
# answered fine, and Novig balances still went blind - because section 1's helper was only ever
# wired into book_live. balances.py, executor._snap_read's callers, signal_alerts.py and
# tracker_build.py each read os.environ["NOVIG_SNAPSHOT_TOKEN"] directly, so the healthy narrow
# token sat unused while the dead broad one took positions, fills, balances and fill reports down
# with it. The staged migration is only worth anything if every read actually goes through it.
#
# ONE legitimate mention of the env var survives: the fallback inside _read_token itself. Anything
# else reading it directly is this defect coming back.
runtime = sorted(set(glob.glob("*.py")) - set(glob.glob("test_*.py")))
direct = []
for f in runtime:
    if f in ("book_live.py", "novig_dispatch_trace.py"):
        continue          # the helper's own fallback; and the audit tool whose SUBJECT is that token
    for i, line in enumerate(open(f).read().split("\n"), 1):
        if "NOVIG_SNAPSHOT_TOKEN" in line and "os.environ" in line:
            direct.append(f"{f}:{i}")
ck("no runtime module reads the broad token directly", direct, [])
bl_direct = [i for i, line in enumerate(open("book_live.py").read().split("\n"), 1)
             if "NOVIG_SNAPSHOT_TOKEN" in line and "os.environ" in line]
ck("book_live reads it in exactly one place (the _read_token fallback)", len(bl_direct), 1)
ck("that one place IS _read_token", "NOVIG_SNAPSHOT_TOKEN" in inspect.getsource(b._read_token), True)

# A dispatch is an authorization, so the refresh dispatch must use the dispatch credential and must
# fail closed without it - never reach for a read token, and never dispatch from a read-only job.
import executor as _ex
rsrc = inspect.getsource(_ex._snap_refresh)
ck("_snap_refresh dispatches with the dispatch credential", "_dispatch_token()" in rsrc, True)
ck("_snap_refresh names no read secret", "SNAPSHOT" not in rsrc.split('"""')[-1]
   and "READ_TOKEN" not in rsrc, True)
for k in ("NOVIG_DISPATCH_TOKEN", "NOVIG_READ_TOKEN", "NOVIG_SNAPSHOT_TOKEN"):
    os.environ.pop(k, None)
ck("no dispatch credential -> no refresh, and no network reached", _ex._snap_refresh(), False)
os.environ["NOVIG_SNAPSHOT_TOKEN"] = "broad-token"
ck("the broad token alone still does NOT dispatch a refresh", _ex._snap_refresh(), False)
ck("and the tripwire was never tripped by either call", REACHED, [])
os.environ["NOVIG_READ_TOKEN"] = "narrow-read"
ck("reads work from the narrow token alone", b._read_token(), "narrow-read")

print()
print("=" * 78)
print(f"PASS {len(OK)}   FAIL {len(BAD)}")
for x in BAD:
    print("  FAILED: " + x)
sys.exit(1 if BAD else 0)

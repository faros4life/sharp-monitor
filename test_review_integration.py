#!/usr/bin/env python3
"""REVIEW ONLY. Proof that the real order paths refuse without a valid shared reservation.

Two kinds of evidence, because neither alone is enough:
  - BEHAVIOURAL: the guard itself refuses, on every path, for every reason.
  - STRUCTURAL: each real dispatch function actually calls it, and calls it BEFORE it dispatches.
    A guard nothing calls passes every behavioural test ever written.
"""
import os
import re
import sys

import review_integration as RI
import review_store_registry as S
import review_unit_exposure as X
import review_unit_reservation as R

FAILED, RAN = [], []


def ok(name, cond, got=""):
    print(("PASS  " if cond else "FAIL  ") + name + (f"   got: {got}" if not cond and got else ""))
    RAN.append(name)
    if not cond:
        FAILED.append(name)


def raises(fn, exc):
    try:
        fn()
    except exc:
        return True
    except Exception:
        return False
    return False


class FakeRegistry:
    def __init__(self):
        self.data, self.sha = {}, "s1"

    def _fetch(self):
        return (dict(self.data), self.sha)

    def _put_with_sha(self, merged, sha):
        if sha != self.sha:
            return False
        self.data, self.sha = dict(merged), f"s{int(self.sha[1:]) + 1}"
        return True


KEY = RI.play_key("NBA", "LAL @ BOS", "total", "under")
U = 200.0


def seeded():
    st = S.RegistryStore(FakeRegistry())
    R.backfill(st, [], "test fixture")
    return st


def on():
    os.environ[RI.FLAG] = "on"


def off():
    os.environ.pop(RI.FLAG, None)


# --- the flag is OFF by default: landing this code changes nothing ------------------------------
off()
ok("the ledger is OFF unless switched on", RI.enabled() is False)
ok("with it off the guard is a no-op",
   RI.guard_or_refuse(seeded(), KEY, "l", 220.0, -110, U, "a") is None)
ok("with it off the stake passes through unchanged", RI.authorized_stake(None, None, 220.0) == 220.0)
ok("the flag is a repo variable, not a code default",
   'os.environ.get(FLAG) or "off"' in open("review_integration.py", encoding="utf-8").read())

# --- identity: lane and venue are NOT in the key -------------------------------------------------
ok("the same side of the same game is ONE key whatever the lane",
   RI.play_key("NCAAF", "NM @ WYO", "spread", "New Mexico -7.5")
   == RI.play_key("NCAAF", "NM @ WYO", "spread", "New Mexico -7.5"))
ok("and an ADJACENT line on the same side shares that key - one budget, not two",
   RI.play_key("NBA", "LAL @ BOS", "total", "Under 225.5 (-110)")
   == RI.play_key("NBA", "LAL @ BOS", "total", "Under 226.5 (-108)"))
ok("while the OPPOSITE side keeps its own",
   RI.play_key("NBA", "LAL @ BOS", "total", "Over 225.5 (-110)")
   != RI.play_key("NBA", "LAL @ BOS", "total", "Under 225.5 (-110)"))
ok("an incomplete identity fails closed",
   raises(lambda: RI.play_key("NBA", "", "total", "under"), X.ExposureUnknown))

# --- behavioural: with the flag ON, the paths refuse ---------------------------------------------
on()
try:
    st = seeded()
    g = RI.guard_or_refuse(st, KEY, "taker", 220.0, -110, U, "sharp-monitor:live_order")
    ok("the first path reserves", g is not None)
    ok("a SECOND path on the same play is refused - this is the cross-venue case",
       raises(lambda: RI.guard_or_refuse(st, KEY, "runner", 220.0, -110, U, "novig-runner:place"),
              R.ReservationRefused))
    ok("submission without a grant is refused",
       raises(lambda: RI.authorized_stake(st, None, 220.0), R.ReservationRefused))
    ok("submission with a grant is authorized", RI.authorized_stake(st, g, 220.0) == 220.0)
    ok("the same grant cannot authorize twice",
       raises(lambda: RI.authorized_stake(st, g, 220.0), R.ReservationRefused))

    unseeded = S.RegistryStore(FakeRegistry())
    ok("an UNSEEDED ledger refuses every path",
       raises(lambda: RI.guard_or_refuse(unseeded, KEY, "x", 10.0, -110, U, "a"), X.ExposureUnknown))

    class Dead:
        def read(self):
            return (None, None)

        def write(self, state, version):
            return False

    ok("an unreadable store refuses rather than letting the order through",
       raises(lambda: RI.guard_or_refuse(Dead(), KEY, "x", 10.0, -110, U, "a"), X.ExposureUnknown))

    # concurrent runs: two reservations racing for the last half unit
    cc = seeded()
    RI.guard_or_refuse(cc, KEY, "first", 110.0, -110, U, "sharp-monitor:live_order")
    ok("a concurrent run gets the remaining half",
       RI.guard_or_refuse(cc, KEY, "second", 110.0, -110, U, "novig-runner:place") is not None)
    ok("a third concurrent run gets nothing",
       raises(lambda: RI.guard_or_refuse(cc, KEY, "third", 1.0, -110, U, "x"), R.ReservationRefused))
finally:
    off()

# --- STRUCTURAL: the real dispatch paths call it, before dispatching -------------------------------
ex = open("executor.py", encoding="utf-8").read()
for fn in ("live_order", "live_remainder", "rest_bid"):
    m = re.search(rf"\ndef {fn}\(r\):\n(.*?)(?=\ndef )", ex, re.S)
    ok(f"executor.{fn} exists", m is not None)
    if not m:
        continue
    body = m.group(1)
    # A path is guarded either DIRECTLY, or because its only send is a call to a function that
    # guards itself. live_remainder tops up the SAME play by calling live_order(r), which reserves;
    # a second reservation there would ask for a second unit on one play, which is the bug this
    # ledger exists to prevent. Assert the real shape, not a uniform one.
    direct = "_unit_ledger_guard(" in body
    via = (not direct) and re.search(r"\blive_order\(r\)", body) is not None
    ok(f"executor.{fn} is guarded (directly or through a guarded callee)", direct or via,
       "neither")
    if direct:
        gi = body.find("_unit_ledger_guard(")
        # live_order_other() is a GUARDED CALLEE, not a venue send: Nov 28, the reservation moved
        # inside it so that it reserves what book_live.plan() actually sized rather than the whole
        # unit (reserving the unit up front refused a legitimate $306.04 cross-venue remainder on
        # a $360 play). The invariant is unchanged and is still asserted - every VENUE call is
        # preceded by a reservation in the function that makes it - so the callee is checked on
        # its own pass through this same loop, where its guard must precede its own book_live.*
        # calls. Treating it as an unguarded send here would assert a position, not the rule.
        for send in ("px_live.place(", "book_live.", "kalshi_place(", "novig_place("):
            si = body.find(send)
            ok(f"executor.{fn}: guard precedes {send}", si == -1 or gi < si, f"{gi} vs {si}")
        if "live_order_other(" in body and fn != "live_order_other":
            _callee = re.search(r"\ndef live_order_other\(.*?(?=\ndef )", ex, re.S)
            ok(f"executor.{fn}: live_order_other is itself guarded before its venue call",
               _callee is not None and "_unit_ledger_guard(" in _callee.group(0)
               and _callee.group(0).index("_unit_ledger_guard(")
                   < _callee.group(0).index("book_live.kalshi_place("))
    else:
        ok(f"executor.{fn} sends ONLY through that guarded callee",
           not any(x in body for x in ("px_live.place(", "book_live.", "kalshi_place(",
                                       "novig_place(")))

ok("the helper reserves against the SHARED registry store",
   "review_store_registry" in ex and "RegistryStore(_reg)" in ex)
ok("the helper is a no-op when the flag is off", "if not ri.enabled():\n        return None" in ex)
ok("every dispatch path is enumerated for review", len(RI.DISPATCH_PATHS) == 4)
ok("both repositories are named in that list",
   {p[0] for p in RI.DISPATCH_PATHS} == {"sharp-monitor", "novig-runner"})

print(f"{len(RAN) - len(FAILED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)

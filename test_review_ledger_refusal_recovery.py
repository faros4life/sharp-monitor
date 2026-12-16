#!/usr/bin/env python3
"""A shared-ledger refusal must never take every lane down with it. Offline.

Peter, 28 Nov, after a 20-hour outage: "Fix both halves of the defect ... Verify that legitimate
reservations are released after proven non-submission, while ambiguous submissions remain
protected."

THE INCIDENT. journal_intent() runs BEFORE the shared ledger is asked, so between the two there is
a window where an exception means: intent written, NOTHING SENT. Only one exit from that window
voided the intent - px_live.place()'s own refusal. The ledger's exit had no handler, so
ReservationRefused propagated out of live_order() with the intent still open, and live_guards()
refused every live order and every resting bid in every lane until Peter cleared it by hand.
Intent e0c756797cbe4d6d did that on 27 Nov across Lane 1, Board V4 and Dogs.

Both halves are driven here, through the production functions:
  HALF 1  authorize() re-reads a read-after-write-stale store instead of trusting one read
  HALF 2  a ledger refusal voids the intent and refuses cleanly, and an AMBIGUOUS one does not"""
import sys

import executor as ex
import review_unit_reservation as R

FAILED, RAN = [], []


def ok(name, cond, got=""):
    print(("PASS  " if cond else "FAIL  ") + name + (f"   got: {got}" if not cond and got != "" else ""))
    RAN.append(name)
    if not cond:
        FAILED.append(name)


# ---------------------------------------------------------------- HALF 1: the stale read
LEG = {"key": "nba|milwaukee vs detroit: total points|total|over",
       "leg_id": "live_order_other|NBA|Milwaukee vs Detroit: Total Points|total|OVER|218.5|-106",
       "status": "open", "asked_stake": 212.0, "american": -106, "unit": 200.0,
       "order_id": "live_order_other|NBA|Milwaukee vs Detroit: Total Points|total|OVER|218.5|-106",
       "actor": "sharp-monitor:live_order_other:novig", "intent_cid": "e0c756797cbe4d6d"}
GRANT = R.Grant(LEG["key"], LEG["leg_id"], 1.06, 212.0, -106, 200.0, LEG["actor"], "v1")


class _Store:
    """A store that serves `stale` pre-PUT reads before the real one - exactly what the GitHub
    contents API did on 27 Nov."""

    def __init__(self, stale=0, legs=None, seeded=True):
        self.stale, self.reads, self.writes = stale, 0, []
        self._legs = LEG if legs is None else legs
        self._seeded = seeded

    def read(self):
        self.reads += 1
        legs = [] if self.reads <= self.stale else ([self._legs] if self._legs else [])
        return ({"seeded": self._seeded, "legs": [dict(l) for l in legs]}, "sha1")

    def write(self, state, version):
        self.writes.append(state)
        return True


R.set_play_matcher(None)
_pause = R._cas_pause
try:
    R._cas_pause = lambda a, **k: None          # no real sleeping in a test
    s = _Store(stale=0)
    R.authorize(s, GRANT, 212.0)
    ok("a reservation visible on the first read authorizes", s.reads == 1, s.reads)

    for _n in (1, 2, 3):
        s = _Store(stale=_n)
        R.authorize(s, GRANT, 212.0)
        ok(f"a reservation hidden by {_n} stale read(s) is found by re-reading, not refused",
           s.reads == _n + 1, s.reads)

    # The bound is real: a reservation that is genuinely absent still refuses.
    s = _Store(stale=99)
    try:
        R.authorize(s, GRANT, 212.0)
        ok("a genuinely absent reservation still REFUSES", False, "authorized!")
    except R.ReservationRefused as e:
        ok("a genuinely absent reservation still REFUSES", "does not correspond" in str(e))
    ok("...after a bounded number of reads, never forever",
       s.reads == R.VERIFY_ATTEMPTS, (s.reads, R.VERIFY_ATTEMPTS))

    # Re-reading must not authorize anything a single good read would have refused.
    _claimed = dict(LEG, actor="someone-else:live_order:novig")
    s = _Store(stale=0, legs=_claimed)
    try:
        R.authorize(s, GRANT, 212.0)
        ok("a leg another runner holds is still refused", False, "authorized!")
    except R.ReservationRefused as e:
        ok("a leg another runner holds is still refused", "disagrees" in str(e), str(e))
    _dead = dict(LEG, status="cancelled")
    s = _Store(stale=0, legs=_dead)
    try:
        R.authorize(s, GRANT, 212.0)
        ok("a leg that is no longer active is still refused", False, "authorized!")
    except R.ReservationRefused as e:
        ok("a leg that is no longer active is still refused", "no longer active" in str(e), str(e))
    s = _Store(stale=0, seeded=False)
    try:
        R.authorize(s, GRANT, 212.0)
        ok("an unseeded ledger still refuses", False, "authorized!")
    except Exception as e:
        ok("an unseeded ledger still refuses", True, type(e).__name__)
finally:
    R._cas_pause = _pause
    R.set_play_matcher(None)

# ---------------------------------------------------------------- HALF 2: the stranded intent
VOIDED, REFUSED, SENT2 = [], [], []
_saved = (ex.void_intent, ex.refuse, ex.tg, ex.push)
try:
    ex.void_intent = lambda cid, book, why, key=None: (VOIDED.append((cid, book, why)), True)[1]
    ex.refuse = lambda r, why, **k: REFUSED.append(why) or {"status": "refused", "reason": why}
    ex.tg = lambda m, *a, **k: SENT2.append(m)
    ex.push = lambda t, m, **k: SENT2.append(t)

    def _r():
        return {"play": {"sport": "NBA", "game": "Milwaukee vs Detroit: Total Points",
                         "bet": "Over 218.5 (-104)", "play_key": "board|NBA|x|total|OVER"},
                "live": {"go": True, "book": "novig", "risk": 212.0,
                         "client_id": "e0c756797cbe4d6d"}}

    VOIDED.clear(); REFUSED.clear()
    res = ex.ledger_refusal(_r(), R.ReservationRefused("grant does not correspond to a reservation in the store"), "novig")
    ok("a ledger refusal VOIDS the write-ahead intent", len(VOIDED) == 1, VOIDED)
    ok("...for the right client id and venue",
       VOIDED and VOIDED[0][0] == "e0c756797cbe4d6d" and VOIDED[0][1] == "novig", VOIDED)
    ok("...and the order is still REFUSED, not sent",
       res.get("status") == "refused" and "shared ledger refused before submission" in res.get("reason", ""), res)
    ok("...naming the underlying cause", "ReservationRefused" in res.get("reason", ""), res)
    ok("...and nothing is alerted when the void succeeded", SENT2 == [], SENT2)

    # A FAILED void is the dangerous case: nothing was sent, but the latch is still held.
    SENT2.clear(); VOIDED.clear()
    ex.void_intent = lambda *a, **k: False
    res = ex.ledger_refusal(_r(), R.ReservationRefused("x"), "novig")
    ok("a FAILED void is announced rather than buried in a counts-only log",
       any("INTENT NOT VOIDED" in str(m) for m in SENT2), SENT2)
    ok("...and the order is still refused", res.get("status") == "refused", res)
    SENT2.clear()

    def _boom(*a, **k):
        raise RuntimeError("registry down")
    ex.void_intent = _boom
    res = ex.ledger_refusal(_r(), R.ReservationRefused("x"), "novig")
    ok("a void that RAISES does not escape - the refusal is still returned",
       res.get("status") == "refused", res)
    ok("...and it is announced too", any("INTENT NOT VOIDED" in str(m) for m in SENT2), SENT2)
finally:
    (ex.void_intent, ex.refuse, ex.tg, ex.push) = _saved

# ---------------------------------------------------------------- the window is the right size
SRC = __import__("inspect").getsource(ex.live_order)
# Nov 28: the non-ProphetX reservation moved INTO live_order_other, where the ladder has already
# sized the order - reserving the whole unit before that refused a legitimate $306.04 cross-venue
# remainder on a $360 play. Its handler moved with it, so this now checks BOTH functions rather
# than counting two handlers in one. The rule is unchanged: every ledger call sits inside a
# handler that voids the write-ahead intent and refuses.
SRC_OTHER = __import__("inspect").getsource(ex.live_order_other)
ok("the ledger call on the NON-ProphetX path is inside a handler, in live_order_other",
   '_unit_ledger_guard(r, "live_order_other", book, stake=stake)' in SRC_OTHER   # Dec 16: reserves the order's own stake
   and "ledger_refusal(r, _lex, book)" in SRC_OTHER)
ok("the ledger call on the ProphetX path is inside the handler too",
   SRC.count("ledger_refusal(r, _lex") == 1, SRC.count("ledger_refusal(r, _lex"))
ok("...and live_order itself no longer reserves before handing off to the other venue",
   "_unit_ledger_guard" not in SRC.split('!= "prophetx"', 1)[-1].split("return live_order_other", 1)[0])
# AMBIGUITY MUST STAY PROTECTED: the dispatch itself is NOT inside the handler, so an exception
# from px_live.place() - where an order may exist - keeps the latch held, as it must.
_after = SRC.split("ledger_refusal(r, _lex", 2)[-1]
ok("the venue dispatch is OUTSIDE the handler, so an ambiguous submission still blocks",
   "px_live.place(" in _after and "try:" not in _after.split("px_live.place(")[0][-200:],
   _after.split("px_live.place(")[0][-120:])
ok("rest_bid has no write-ahead intent to strand, so it needs no void",
   "journal_intent" not in __import__("inspect").getsource(ex.rest_bid))

print(f"\n{len(RAN) - len(FAILED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)

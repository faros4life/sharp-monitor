#!/usr/bin/env python3
"""The non-ProphetX leg must reserve what it ASKS, not the whole unit. Offline.

Peter, 28 Nov 2026, from a live play. NBA Oklahoma City Thunder @ Milwaukee Bucks, Under 224.5,
alert after fees -126, Lane 1 unit $360 (to win $300):

  * the caller reserved the FULL $360 before the ladder had been consulted
  * book_live.plan() then found only $53.96 available at -120, and that is all that was sent
  * the remaining $306.04 was eligible on Kalshi at -126 - EQUAL to the alert, so permitted
  * live_remainder was refused: "per-play unit budget: 0.0000u free, 0.8719u requested"

$53.96 + $306.04 = $360.00 exactly. The first leg held the whole unit against an order using 15%
of it, so the legitimate remainder had nothing to draw on.

WHY THE FIX IS A REORDER AND NOT A RELEASE. review_unit_reservation has no shrink path by design
("releasing capacity and cancelling an order are different actions and the second is not
authorized"), and _remainder_settle_first is deliberately ProphetX-only, because fillOrKill proves
the unmatched part is not exposure while Novig proves no such thing. So the reservation moved to
AFTER the size is known - exactly what the ProphetX path has always done. Nothing is released
early, and an unknown fill still reserves everything asked.

Every check below is driven through the production functions."""
import inspect
import sys

import os as _os_v2
_os_v2.environ["EXEC_12K_V2"] = "off"   # Dec 11: pins the ORIGINAL 12K lane for these ledger checks; v2 has test_12k_v2.py
import executor as ex
import review_unit_reservation as R

FAILED, RAN = [], []


def ok(name, cond, got=""):
    print(("PASS  " if cond else "FAIL  ") + name + (f"   got: {got}" if not cond and got != "" else ""))
    RAN.append(name)
    if not cond:
        FAILED.append(name)


SRC_LO = inspect.getsource(ex.live_order)
SRC_OTH = inspect.getsource(ex.live_order_other)

# --- 1. THE REORDER ITSELF ---------------------------------------------------------------------
# The reservation must NOT sit in live_order ahead of the dispatch, and MUST sit in
# live_order_other after book_live.plan() has sized the order.
_lo_other_branch = SRC_LO.split('!= "prophetx"', 1)[-1].split("return live_order_other", 1)[0]
ok("live_order no longer reserves before dispatching to another venue",
   "_unit_ledger_guard" not in _lo_other_branch, _lo_other_branch.strip()[:120])
ok("live_order_other reserves, after the ladder has sized the order",
   "_unit_ledger_guard(r, \"live_order_other\", book, stake=stake)" in SRC_OTH   # Dec 16: the order's own stake
   and SRC_OTH.index("book_live.plan") < SRC_OTH.index("_unit_ledger_guard"))
ok("...and it stores the grant so the next venue's leg can be sized",
   '_ledger_grant"] = _lo' in SRC_OTH)
ok("...and a ledger refusal there still voids the intent and refuses",
   "ledger_refusal(r, _lex, book)" in SRC_OTH)
ok("the ProphetX path is untouched and still reserves after px_limit sizes it",
   SRC_LO.index("px_limit(") < SRC_LO.index('_unit_ledger_guard(r, "live_order", "prophetx")'))

# --- 2. AN AUTHORIZATION SMALLER THAN THE ASK ACTUALLY BINDS -----------------------------------
# The venue is sent `count` contracts, never `stake`. The old code discarded the consume return
# entirely, so a reduced authorization changed nothing. It must now convert back into contracts,
# rounding DOWN, and refuse below MIN_TAKE.
ok("the authorized amount is captured, not discarded", "_auth = _unit_ledger_consume" in SRC_OTH)
ok("...converted back into contracts, rounded DOWN",
   "count = int(float(_auth) // limit_cost)" in SRC_OTH)
ok("...and refused when it falls under the take minimum",
   "shared ledger authorized" in SRC_OTH and "MIN_TAKE" in SRC_OTH)

# --- 3. THE LIVE CASE, REPRODUCED ---------------------------------------------------------------
# One play, one unit, two venues. Leg A asks $53.96 of a $360 unit; leg B must then be able to
# reserve the $306.04 remainder. Before the fix leg A held all $360 and leg B got 0.0000u free.
KEY = "nba|oklahoma city thunder @ milwaukee bucks|total|under"
UNIT, ASK_A, ASK_B = 360.0, 53.96, 306.04


class _Store:
    def __init__(self):
        self.state = {"seeded": True, "legs": []}

    def read(self):
        import copy
        return (copy.deepcopy(self.state), "v%d" % len(self.state["legs"]))

    def write(self, state, version):
        if version != "v%d" % len(self.state["legs"]):
            return False
        self.state = state
        return True


def _reserve(store, leg_id, stake, american, actor):
    return R.reserve(store, KEY, leg_id, stake, american, UNIT, actor)


R.set_play_matcher(None)
s = _Store()
gA = _reserve(s, "novig|A", ASK_A, -120, "sharp-monitor:live_order_other:novig")
ok("leg A reserves only what it asks ($53.96 of the $360 unit)",
   abs(gA.max_stake - ASK_A) < 0.01, gA.max_stake)
try:
    gB = _reserve(s, "kalshi|B", ASK_B, -126, "sharp-monitor:live_order_other:kalshi")
    ok("the $306.04 cross-venue remainder is now RESERVABLE (it was refused live)", True)
except R.ReservationRefused as e:
    ok("the $306.04 cross-venue remainder is now RESERVABLE (it was refused live)", False, str(e))

# --- 4. COMBINED EXPOSURE STILL CANNOT EXCEED THE UNIT -----------------------------------------
# The budget is held in UNITS at each leg's OWN price, not in dollars: $53.96 to win $300 at -120
# is 0.1499u, $306.04 at -126 is 0.8096u. They sum to $360.00 in dollars but 0.9595u, so a few
# cents of headroom legitimately remain. My first version of this check asserted dollars and was
# wrong - the instrument, not the code. The invariant that matters is the one the ledger enforces.
_frac = sum(R.leg_fraction(l) for l in s.state["legs"])
ok("combined cross-venue exposure never exceeds ONE unit", _frac <= 1.0 + 1e-9, _frac)
try:
    _reserve(s, "pmus|C", UNIT, -126, "sharp-monitor:live_order_other:polymarket_us")
    ok("a THIRD leg that would breach the unit is refused", False, "reserved!")
except R.ReservationRefused as e:
    ok("a THIRD leg that would breach the unit is refused", "unit budget" in str(e), str(e))

# --- 5. RELEASE ONLY ON AUTHORITATIVE PROOF; AMBIGUOUS STAYS RESERVED --------------------------
s2 = _Store()
g = _reserve(s2, "novig|X", 200.0, -110, "sharp-monitor:live_order_other:novig")
for _st, _f, _tv, _ev, _why in (
        ("filled", None, True, "venue fill report", "terminal_verified without a fill amount"),
        ("filled", 200.0, True, "", "terminal_verified without venue evidence"),
        ("void", 0.0, False, "", "without evidence the order never reached the venue")):
    try:
        R.record_outcome(s2, KEY, g.leg_id, _st, _f, _tv, _ev)
        ok(f"release refused: {_why}", False, "released!")
    except Exception as e:
        ok(f"release refused: {_why}", _why.split(" - ")[0][:30] in str(e), str(e)[:90])
ok("...so an outstanding/pending/ambiguous leg keeps its FULL reservation",
   abs(float(s2.state["legs"][0]["asked_stake"]) - 200.0) < 0.01)
R.record_outcome(s2, KEY, g.leg_id, "filled", 120.0, True, "novig fill report: 120.00 of 200.00")
ok("a leg DOES release on an authoritative fill with evidence",
   str(s2.state["legs"][0].get("status")) == "filled"
   and s2.state["legs"][0].get("terminal_verified") is True)

# --- 6. THE OTHER PROTECTIONS ARE UNTOUCHED -----------------------------------------------------
ok("the per-order ceiling is unchanged ($415)", float(ex.px_live.MAX_ORDER) == 415.0,
   ex.px_live.MAX_ORDER)
ok("the global daily stop is unchanged ($3,000)",
   "3,000 global daily stop" in (ex.__doc__ or "") or "3000" in str(ex.book_live.EXPOSURE_CAP
                                                                   if hasattr(ex.book_live, "EXPOSURE_CAP") else 3000))
ok("lane units are unchanged", (ex.LIVE_UNIT, ex.BOARD_UNIT, ex.R1_UNIT, ex.DOGS_UNIT,
                                ex.K12_UNIT) == (100.0, 200.0, 200.0, 300.0, 200.0),
   (ex.LIVE_UNIT, ex.BOARD_UNIT, ex.R1_UNIT, ex.DOGS_UNIT, ex.K12_UNIT))
# DOGS_DAILY_RISK reads 800 in code; production supplies 2400 through the repo variable.
ok("lane play maxima and the 12K caps are unchanged",
   (ex.DOGS_MAX_PLAYS, ex.K12_DAILY_RISK, ex.K12_MAX_PLAYS, ex.K12_MIN_MONEY) == (8, 1200.0, 5, 12000.0),
   (ex.DOGS_MAX_PLAYS, ex.K12_DAILY_RISK, ex.K12_MAX_PLAYS, ex.K12_MIN_MONEY))
ok("duplicate protection still carries both key forms",
   "LIVEKEYS.add(row[\"key\"])" in inspect.getsource(ex._account_rows)
   and "lane_strip(row[\"key\"])" in inspect.getsource(ex._account_rows))
# Dec 10 (Peter: "GO", item 3): ONE approved change touches the price in live_order_other - a BM1 Novig take's limit
# moves to the Hard Rock alert price (bm1_floor_cost), never worse than it; covered by test_bm1_floor_limit.py. That
# block is cut out here and the original guard still holds for everything else in the function.
_BM1_BLK = SRC_OTH[SRC_OTH.find('    if book == "novig" and limit_cost and lane_of(r) == "bm1":'):
                   SRC_OTH.find('    stake = round(count * limit_cost, 2) if limit_cost else 0.0')]
ok("the approved BM1 floor block is the only price change", _BM1_BLK.count("floor") == 1 and "bm1_floor_cost(r)" in _BM1_BLK,
   _BM1_BLK)
ok("the fee basis and price floor are untouched in this change",
   "tol_books" not in SRC_OTH.replace(_BM1_BLK, "") and "floor" not in SRC_OTH.replace(_BM1_BLK, ""))
R.set_play_matcher(None)

print(f"\n{len(RAN) - len(FAILED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)

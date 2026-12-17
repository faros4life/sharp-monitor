#!/usr/bin/env python3
"""12K execution: immediate take AND a resting bid at the fee-adjusted alert price. Offline.

Peter, 28 Nov: "12K must support both immediate execution and resting bids at the fee-adjusted
alert price. Keep the approved $200 unit, $1,200 daily risk cap and five-play maximum."

The lane had NO resting coverage of any kind when this file was written - `grep -l 12k` matched no
rest test - so every claim about 12K resting was an inference from the fact that rest_wanted() is
not lane-gated. That is the same no-op-that-looks-like-success this repo keeps paying for, so each
claim below is driven through the production functions rather than read off the source.

Driven here: rest_wanted() for the three ways a 12K play reaches the resting path, rest_bid() for
the price it rests at, the unit it sizes to, and each of the three caps, and the OFF switch on BOTH
submission paths."""
import inspect
import os
import sys
from datetime import datetime, timedelta, timezone

import os as _os_v2
_os_v2.environ["EXEC_12K_V2"] = "off"   # Dec 11: these tests pin the ORIGINAL 12K strategy (retired); v2 is tested in test_12k_v2.py
import executor as ex
ex.POSITIONS_BLOCK["venues"] = []   # Dec 17: positions read OK in these order-path tests; the block itself: test_positions_block.py

FAILED, RAN = [], []


def ok(name, cond, got=""):
    print(("PASS  " if cond else "FAIL  ") + name + (f"   got: {got}" if not cond and got != "" else ""))
    RAN.append(name)
    if not cond:
        FAILED.append(name)


RB = inspect.getsource(ex.rest_bid)

KP = {"source": "12k", "play_key": "12k|NFL|Chicago @ Detroit|side|Detroit", "sport": "NFL",
      "game": "Chicago @ Detroit", "bet": "Detroit +2.5 (-108)", "start_utc": "2030-01-01T00:00:00Z"}

# The alert's own after-fee number for this play. -108 is what k12_plays puts in k12_entry as
# price_after_fee, and it is the ONLY price the resting leg may use.
_DEF = {"price_after_fee": -108, "line": 2.5}


def _r(live, verdict="WOULD PLACE", reason=None, books=None, entry=_DEF):
    # entry={} is the unknown-price case under test and {} is falsy, so `entry or _DEF` would
    # silently restore a price and the measurement would be the bug.
    return {"play": dict(KP), "books": books if books is not None else {}, "verdict": verdict,
            "reason": reason, "live": live, "entry": _DEF if entry is _DEF else entry}


# --- 1. THE LANE IS WIRED INTO THE RESTING PATH AT ALL -----------------------------------------
# _REST_LANE_GATES is a local inside rest_bid, not a module attribute, so it is read from the
# source here - but every behavioural claim below drives the function instead.
ok("12k has a resting-path gate", '"12k": k12_gate' in RB, RB.count("k12_gate"))
ok("the approved unit is $200", ex.K12_UNIT == 200.0, ex.K12_UNIT)
ok("the approved daily risk cap is $1,200", ex.K12_DAILY_RISK == 1200.0, ex.K12_DAILY_RISK)
ok("the approved play maximum is 5", ex.K12_MAX_PLAYS == 5, ex.K12_MAX_PLAYS)
ok("the resting leg sizes to the 12K unit, not the default",
   ex.unit_for("12k") == 200.0 and ex.unit_for(None) != 200.0,
   (ex.unit_for("12k"), ex.unit_for(None)))

_live, _rb = ex.px_live.LIVE, ex.REST_BOOKS
try:
    ex.px_live.LIVE, ex.REST_BOOKS = True, ("novig", "kalshi")

    # --- 2. THE THREE WAYS A 12K PLAY REACHES A RESTING BID ------------------------------------
    ok("no live book at the alert number -> rest",
       ex.rest_wanted(_r({"go": False, "lane": "12k",
                          "why": ["no live book has the alert number or better"]})) is True)
    ok("a price skip -> rest",
       ex.rest_wanted(_r({"go": False, "lane": "12k", "why": ["price: moved"]},
                         verdict="SKIP", reason="price: moved")) is True)
    ok("an EMPTY fill-or-kill rests the full unit",
       ex.rest_wanted(_r({"go": True, "lane": "12k", "risk": 200.0,
                          "order": {"status": "placed", "fills_read": True, "filled_stake": 0}})) is True)
    _part = _r({"go": True, "lane": "12k", "risk": 200.0,
                "order": {"status": "placed", "fills_read": True, "filled_stake": 75.0}})
    ok("a PARTIAL fill rests only the unfilled part, so take+rest cannot exceed the unit",
       ex.rest_wanted(_part) is True and _part["live"]["rest_risk"] == 125.0,
       _part["live"].get("rest_risk"))

    # --- 3. WHAT MUST NEVER REST --------------------------------------------------------------
    ok("an unexplained venue refusal does not rest",
       ex.rest_wanted(_r({"go": True, "lane": "12k", "risk": 200.0,
                          "order": {"status": "refused", "fills_read": True, "filled_stake": 0}})) is False)
    ok("an errored leg anywhere in the play does not rest",
       ex.rest_wanted(_r({"go": True, "lane": "12k", "risk": 200.0,
                          "order": {"status": "placed", "fills_read": True, "filled_stake": 0},
                          "more": [{"status": "error"}]})) is False)
    # An UNREAD fill is not an empty one. _got() prices it at the full asked stake, so the
    # remainder is zero and nothing rests - the same fail-closed rule the ProphetX unknown-fill
    # correction put on the take path.
    ok("an unread fill does not rest (fail closed, never assume empty)",
       ex.rest_wanted(_r({"go": True, "lane": "12k", "risk": 200.0,
                          "order": {"status": "placed", "asked_stake": 200.0}})) is False)

    # --- 4. THE PRICE, THE UNIT AND THE CAPS, DRIVEN THROUGH rest_bid() -----------------------
    class _Reg:
        enabled = staticmethod(lambda: True)
        submission_held = staticmethod(lambda k: None)
        claim_submission = staticmethod(lambda k, c: True)
        released = []

        @staticmethod
        def release_submission(k, c):
            _Reg.released.append(k)
            return True

    _saved = (ex.registry, ex.committed_risk, ex.live_guards, ex.journal_latch_why,
              ex.rest_pre_alert, dict(ex.K12), ex.K12_DAILY_RISK, ex._unit_ledger_mode,
              ex._unit_ledger_guard, ex.rest_revalidate)
    _seen_price = {}
    try:
        ex.registry = _Reg
        ex.committed_risk = lambda k: (0.0, None)
        ex.live_guards = lambda: (True, "")
        ex.journal_latch_why = lambda: None
        ex._unit_ledger_mode = lambda: "on"

        ex.rest_pre_alert = lambda *a, **k: True   # a capped bid must refuse BEFORE this
        # The price, the unit and the venue all arrive together at the shared-ledger guard, which
        # is the last thing rest_bid does before the venue's place() call. Spying there reads the
        # production values rather than re-deriving them.
        _realguard = ex._unit_ledger_guard

        def _spy(r, path, book=None, stake=None, shown=None, unit=None):
            _seen_price[book] = (shown, stake, unit)
            raise RuntimeError("spy: stop before any venue call")
        ex._unit_ledger_guard = _spy
        ex.rest_revalidate = lambda r, b, ln: (True, "", (r.get("books") or {}).get(b) or {})
        _BOOKS = {b: {"status": "ok", "exact_line": True, "line": 2.5, "alert_line": 2.5,
                      "am": -108, "kalshi_buy": [], "novig": {}} for b in ("novig", "kalshi")}
        ex.K12_DAILY_RISK = 1200.0
        _far = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat().replace("+00:00", "Z")

        def _bid(entry=_DEF, books=None, **k12):
            ex.K12.clear()
            ex.K12.update({"known": True, "keys": set(), "risk": 0.0, **k12})
            _seen_price.clear()
            r = _r({"go": False, "lane": "12k",
                    "why": ["no live book has the alert number or better"]}, entry=entry,
                   books=_BOOKS if books is None else books)
            r["play"]["start_utc"] = _far
            return ex.rest_bid(r)

        res = _bid(entry={})
        ok("an unknown after-fee price refuses rather than guessing a resting number",
           str(res.get("reason") or "").startswith("alert after-fee price unknown"), res)

        _Reg.released = []
        res = _bid(risk=1200.0)
        ok("a resting 12K bid refuses at the $1,200 daily risk cap",
           res["status"] == "refused" and "daily risk limit" in res["reason"], res)
        ok("...and the submission claim is released on that refusal",
           _Reg.released == [ex.lane_strip(KP["play_key"]) + "|rest"], _Reg.released)
        ok("...before any venue was quoted a price", _seen_price == {}, _seen_price)

        res = _bid(keys={f"k{i}" for i in range(5)})
        ok("a resting 12K bid refuses at the five-play maximum",
           res["status"] == "refused" and "play cap" in res["reason"], res)

        res = _bid(known=False)
        ok("unknown 12K exposure refuses (fail closed)",
           res["status"] == "refused" and "exposure unknown" in res["reason"], res)

        res = _bid()
        ok("within every cap the lane gate does NOT refuse the bid",
           "daily risk limit" not in str(res.get("reason") or "")
           and "play cap" not in str(res.get("reason") or "")
           and "exposure unknown" not in str(res.get("reason") or ""), res)
        ok("...and the price it reserves against is the alert's own after-fee number",
           _seen_price and {p for p, _s, _u in _seen_price.values()} == {-108}, _seen_price)
        ok("...sized at the lane's $200 unit, not the $300 default",
           _seen_price and {u for _p, _s, u in _seen_price.values()} == {200.0}, _seen_price)
        ok("...on Novig or Kalshi only - PMUS is never quoted a resting bid",
           set(_seen_price) <= {"novig", "kalshi"}, sorted(_seen_price))

        # --- 5. THE OFF SWITCH BLOCKS THE RESTING PATH, NOT JUST THE TAKE --------------------
        # The switch does NOT live in k12_gate - it is read in the dispatch branch, which writes
        # "12K lane not switched on" into live.why. rest_wanted() admits exactly one non-go
        # reason, so that message is what stops the maker leg. Asserting the gate here instead
        # would have tested the wrong mechanism and called a working switch broken.
        ok("k12_gate itself does not read the switch (the dispatch branch does)",
           ex.k12_gate(200.0, "12k|probe")[0] is True)
        ex.K12.clear()
        ex.K12.update({"known": True, "keys": set(), "risk": 0.0})
        ok("a 12K play blocked by the OFF switch never reaches a resting bid",
           ex.rest_wanted(_r({"go": False, "lane": "12k",
                              "why": ["12K lane not switched on (EXEC_12K_LIVE)"]})) is False)
        ok("...and that is the exact string the dispatch branch writes",
           "12K lane not switched on (EXEC_12K_LIVE)"
           in inspect.getsource(ex.main))
    finally:
        (ex.registry, ex.committed_risk, ex.live_guards, ex.journal_latch_why,
         ex.rest_pre_alert, _k, ex.K12_DAILY_RISK, ex._unit_ledger_mode,
         ex._unit_ledger_guard, ex.rest_revalidate) = _saved
        ex.K12.clear()
        ex.K12.update(_k)
finally:
    ex.px_live.LIVE, ex.REST_BOOKS = _live, _rb

# --- 6. THE PRICE ACTUALLY POSTED TO THE VENUE -------------------------------------------------
# These two used to be source greps: `'p_star = american_to_prob(int(af))' in RB`. An independent
# mutation review drove `p_star = american_to_prob(int(af)) + 0.02` through the whole 222-file
# suite and it stayed GREEN - the grep is satisfied by the mutated line as a PREFIX, and the one
# behavioural price check above reads `shown=int(af)`, the number handed to the ledger, not the
# number handed to the venue. The mutant posted a resting bid at an implied -113 against a -108
# alert: worse than the alert, which is the single thing this lane must never do. So the price is
# now read where it is actually submitted - novig_place's and kalshi_place's own arguments.
_live2, _rb2 = ex.px_live.LIVE, ex.REST_BOOKS
_posted = {}
_saved2 = (ex.registry, ex.committed_risk, ex.live_guards, ex.journal_latch_why, ex.rest_pre_alert,
           ex.rest_revalidate, ex._unit_ledger_mode, ex._unit_ledger_guard, ex._unit_ledger_consume,
           dict(ex.K12), ex.book_live.novig_place, ex.book_live.kalshi_place,
           ex.tg, ex.push, ex.gmail)
try:
    ex.px_live.LIVE, ex.REST_BOOKS = True, ("novig", "kalshi")
    ex.registry = type("R", (), {"enabled": staticmethod(lambda: True),
                                 "submission_held": staticmethod(lambda k: None),
                                 "claim_submission": staticmethod(lambda k, c: True),
                                 "release_submission": staticmethod(lambda k, c: True)})
    ex.committed_risk = lambda k: (0.0, None)
    ex.live_guards = lambda: (True, "")
    ex.journal_latch_why = lambda: None
    ex.rest_pre_alert = lambda *a, **k: True
    # "on", not "off": k12_gate now REQUIRES the shared ledger enforced (Peter, 28 Nov), so a stub
    # saying "off" makes the lane gate refuse and nothing is ever posted - which is exactly what
    # this harness saw the moment that precondition landed. The guard and consume below are the
    # no-ops; the MODE has to read as production reads it.
    ex._unit_ledger_mode = lambda: "on"
    ex._unit_ledger_guard = lambda *a, **k: None
    ex._unit_ledger_consume = lambda *a, **k: None
    ex.rest_revalidate = lambda r, b, ln: (True, "", (r.get("books") or {}).get(b) or {})
    # A PLACED resting bid notifies, and executor.gmail() raises SystemExit without credentials -
    # which killed this file silently (exit 1, no traceback, no summary line) until it was stubbed.
    ex.tg = lambda *a, **k: None
    ex.push = lambda *a, **k: None
    ex.gmail = lambda *a, **k: None
    ex.book_live.novig_place = lambda oid, c, q, note, ms, key: (
        _posted.__setitem__("novig", c), {"status": "placed"})[1]
    ex.book_live.kalshi_place = lambda tk, side, c, n, note, exp: (
        _posted.__setitem__("kalshi", c), {"status": "placed"})[1]
    ex.K12.clear()
    ex.K12.update({"known": True, "keys": set(), "risk": 0.0})
    _far2 = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat().replace("+00:00", "Z")

    # THE INVARIANT, STATED IN MONEY RATHER THAN IN THE VENUE'S OWN ARITHMETIC.
    #
    # An independent review broke the previous version of this block and was right to. It asserted
    # `_c <= _p_alert`, comparing the venue's PRE-FEE submitted cost against the alert's AFTER-FEE
    # probability (`af` IS price_after_fee). On Kalshi those differ by the whole fee - about 1.75c
    # at 50c - so the assertion was slack by that much, and six mutations posted bids WORSE than
    # the alert while the entire 222-file suite stayed green. The backup assertion was worse: it
    # rebuilt the expected price with kalshi_cost_for(), the production converter, so it was
    # tautological for any mutation inside that converter.
    #
    # So the fee is computed HERE, from the published model and nothing else:
    #     Kalshi after-fee cost = c + coef*c*(1-c)      (bc.TAKER_COEF["kalshi"])
    #     Novig  after-fee cost = c                     (no taker fee on this leg)
    # and the test asserts what the lane actually promises: the AFTER-FEE cost of the bid we post
    # is never worse than the alert's after-fee price. Swept over a price GRID, because two of the
    # six surviving mutations were conditional on the price (af <= -200, af == -105) and four fixed
    # points could not see them.
    def _after_fee(book, c):
        if book == "kalshi":
            k = float(ex.bc.TAKER_COEF["kalshi"])
            return c + k * c * (1.0 - c)
        return c

    _GRID = sorted(set([a for a in range(-400, -99, 7)] + [a for a in range(100, 401, 7)]
                       + [-105, -108, -110, -130, -200, -201, -250, 120, 155]))
    _worse, _missing, _checked = [], [], 0
    for _am in _GRID:
        _p_alert = ex.american_to_prob(_am)
        for _bk, _extra in (("novig", {"outcome_id": "o1", "buy_levels": [{"price": 0.51},
                                                                         {"price": 0.52}]}),
                            ("kalshi", {"kalshi_buy": [{"ticker": "T1", "buy": "yes"}]})):
            _posted.clear()
            ex.REST_BOOKS = (_bk,)
            _bks = {_bk: dict({"status": "ok", "exact_line": True, "line": 2.5,
                               "alert_line": 2.5, "am": _am}, **_extra)}
            _rr = _r({"go": False, "lane": "12k",
                      "why": ["no live book has the alert number or better"]},
                     entry={"price_after_fee": _am, "line": 2.5}, books=_bks)
            _rr["play"]["start_utc"] = _far2
            ex.rest_bid(_rr)
            _c = _posted.get(_bk)
            if _c is None:
                _missing.append((_bk, _am))
                continue
            _checked += 1
            if _after_fee(_bk, _c) > _p_alert + 1e-9:
                _worse.append((_bk, _am, round(_c, 4), round(_after_fee(_bk, _c), 6),
                               round(_p_alert, 6)))
    ok(f"no resting bid is posted WORSE than the alert, after fees ({_checked} checked)",
       not _worse, _worse[:6])
    ok("...and the sweep exercised both venues across the whole grid",
       _checked >= int(2 * len(_GRID) * 0.8), (_checked, 2 * len(_GRID), _missing[:4]))

finally:
    (ex.registry, ex.committed_risk, ex.live_guards, ex.journal_latch_why, ex.rest_pre_alert,
     ex.rest_revalidate, ex._unit_ledger_mode, ex._unit_ledger_guard, ex._unit_ledger_consume,
     _k2, ex.book_live.novig_place, ex.book_live.kalshi_place,
     ex.tg, ex.push, ex.gmail) = _saved2
    ex.K12.clear()
    ex.K12.update(_k2)
    ex.px_live.LIVE, ex.REST_BOOKS = _live2, _rb2

ok("no price tolerance is applied on the resting path for any lane",
   "dogs_tol" not in RB and "TOL" not in RB)
ok("an unproven lane still cannot reach a venue", "could not be proven" in RB)

print(f"\n{len(RAN) - len(FAILED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)

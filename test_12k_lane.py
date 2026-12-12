#!/usr/bin/env python3
"""12K lane: NFL 12K all-three-books ML trigger, spread play, 4-48h first print (12-24h until Dec 6). Offline.

Peter's decision, 28 Nov 2026, and his instruction when commissioning it: "build it but don't turn
it on." So the first thing asserted is that it ships OFF, and the second is that the one input that
is NOT settled - what "12K" filters on - fails CLOSED rather than guessing a cohort.

The lane RESTS at the alert number. It was built take-only from the spec's "one attempt per book";
Peter then asked for both lanes "running the right way with resting bids at the alert number"
(28 Nov), so it is registered in rest_bid's _REST_LANE_GATES with its own gate. Registration there
is asserted below, because a lane absent from that table is silently refused - which was the
deliberate behaviour before and would now be a lane that never rests while looking as if it does."""
import inspect
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import os as _os_v2
_os_v2.environ["EXEC_12K_V2"] = "off"   # Dec 11: these tests pin the ORIGINAL 12K strategy (retired); v2 is tested in test_12k_v2.py
import executor as ex

FAILED, RAN = [], []


def ok(name, cond, got=""):
    print(("PASS  " if cond else "FAIL  ") + name + (f"   got: {got}" if not cond and got != "" else ""))
    RAN.append(name)
    if not cond:
        FAILED.append(name)


HERE = os.path.dirname(os.path.abspath(__file__))
SRC = open(os.path.join(HERE, "executor.py"), encoding="utf-8").read()
FEED = [x for x in json.load(open(os.path.join(HERE, "liquidity", "alerts.json")))["alerts"]
        if isinstance(x, dict)]
NOW = datetime.now(timezone.utc)

# --- 1. ships OFF, and two independent stops -------------------------------------------------
ok("ships OFF with the variable unset",
   ex.K12_LIVE is False or os.environ.get("EXEC_12K_LIVE", "").lower() == "on")
ok("the code default is off, whatever the variable says",
   '(os.environ.get("EXEC_12K_LIVE") or "off")' in SRC)
ok("OFF puts a reason in `why` before any gate is asked",
   'why = [] if K12_LIVE else ["12K PAUSED (the original 12K is disabled; only v2 runs)"' in SRC
   and '"12K lane not switched on (EXEC_12K_LIVE)"]' in SRC)
# Dec 11 4:28 PM (Peter: "PAUSE 12K"): paused in code, whatever the variable says
ok("PAUSED in code by default: K12_LIVE is False even with EXEC_12K_LIVE=on",
   ex.K12_PAUSED is True and ex.K12_LIVE is False)

# --- 2. the unit is Peter's: to win $200, $200 risked at plus --------------------------------
ok("the lane unit is $200", ex.K12_UNIT == 200.0 and ex.unit_for("12k") == 200.0)
_r, _w = ex.live_stake(-130, ex.K12_UNIT)
ok("at minus money it sizes to WIN $200", round(_w, 2) == 200.0 and round(_r, 2) == 260.0, (_r, _w))
_r, _w = ex.live_stake(140, ex.K12_UNIT)
ok("at plus money it RISKS $200", round(_r, 2) == 200.0, (_r, _w))
ok("the branch sizes from K12_UNIT, never another lane's (v2 sizes from its own tier unit, test_12k_v2.py)",
   "live_stake(lc[\"shown\"], (_U if _ttr else _U / 2.0) if _v2 else K12_UNIT)" in SRC)   # Dec 12: v2 take_then_rest = whole unit

# --- 3. the 12K trigger: per-book THIS-SIDE depth, all three books, on the ML entry ------------
# Peter's registered definition, relayed 28 Nov. It is NOT the row's new_money and NOT a cross-row
# join: it reads depth_by_book's per-book `this_side` on ONE moneyline entry. My first build read
# `new_this_side` and concluded the cohort was empty; the field was the bug, not the feed.
ok("the trigger books are Kalshi, Novig and ProphetX",
   ex.K12_TRIGGER_BOOKS == ("kalshi", "novig", "prophetx"))
_ml = {"league": "NFL", "market": "moneyline", "price_american": -110,
       "depth_by_book": {b: {"this_side": 20000} for b in ex.K12_TRIGGER_BOOKS}}
ok("$12k+ this-side depth on all three books qualifies", ex.k12_trigger_ok(_ml) is True)
for _b in ex.K12_TRIGGER_BOOKS:
    _d = {k: {"this_side": 20000} for k in ex.K12_TRIGGER_BOOKS}
    _d.pop(_b)
    ok(f"a book ABSENT from depth_by_book counts as $0 and fails ({_b})",
       ex.k12_trigger_ok(dict(_ml, depth_by_book=_d)) is False)
    ok(f"...and ${ex.K12_MIN_MONEY:,.0f} minus a dollar fails too ({_b})",
       ex.k12_trigger_ok(dict(_ml, depth_by_book={**_d, _b: {"this_side": ex.K12_MIN_MONEY - 1}})) is False)
ok("book names are matched case-insensitively",
   ex.k12_trigger_ok(dict(_ml, depth_by_book={"Kalshi": {"this_side": 20000},
                                               "NOVIG": {"this_side": 20000},
                                               "ProphetX": {"this_side": 20000}})) is True)
ok("new_money is NOT the trigger - a huge new_money with thin depth fails",
   ex.k12_trigger_ok(dict(_ml, new_money=5_000_000,
                           depth_by_book={b: {"this_side": 10} for b in ex.K12_TRIGGER_BOOKS})) is False)
ok("the trigger is read on the MONEYLINE, never the spread",
   ex.k12_trigger_ok(dict(_ml, market="spread")) is False)
ok("a non-NFL entry never qualifies",
   ex.k12_qualifies(dict(_ml, league="NCAAF")) is False and ex.k12_qualifies(_ml) is True)
ok("the league is read from `league`, not `sport` (every feed row has sport None)",
   all(x.get("sport") is None for x in FEED[:200]) and 'x.get("league")' in SRC)

# Peter's worked example, which is the acceptance case: Detroit, Kalshi $3,774,670 / Novig $61,428 /
# ProphetX $39,131 - all three over $12k. Kalshi's is full-book depth; his instruction was explicit
# that this is the rule as registered and backtested, so it is asserted, not re-derived.
_det = {"league": "NFL", "market": "moneyline", "price_american": -110,
        "depth_by_book": {"kalshi": {"this_side": 3774670}, "novig": {"this_side": 61428},
                          "prophetx": {"this_side": 39131}}}
ok("ACCEPTANCE: Peter's Detroit example qualifies", ex.k12_trigger_ok(_det) is True)
ok("...and it is present in the real feed with those exact depths",
   any(ex.k12_book_depth(x, "kalshi") == 3774670 and ex.k12_book_depth(x, "novig") == 61428
       and ex.k12_book_depth(x, "prophetx") == 39131 for x in FEED))

# --- 4. the lane fires on the real feed ------------------------------------------------------
# Replayed at one second after a qualifying in-window print, because the snapshot's games have
# started: with the real `now` they are correctly excluded, which is not the same as not working.
_elig = sorted([x for x in FEED if ex.iso_t(x.get("alerted_utc"))],
               key=lambda x: ex.iso_t(x["alerted_utc"]))
_taken, _pick = [], None
for _x in _elig:
    if not ex.k12_qualifies(_x) or any(ex.k12_same_game(_x, _t) for _t in _taken):
        continue
    _taken.append(_x)
    _at, _st = ex.iso_t(_x["alerted_utc"]), ex.iso_t(_x.get("start_utc"))
    if _at and _st and ex.K12_LEAD_LO <= (_st - _at).total_seconds() / 60.0 < ex.K12_LEAD_HI:
        _pick = _x
        break
ok("the real feed contains qualifying in-window triggers", _pick is not None)
_plays, _ = ex.k12_select(FEED, ex.iso_t(_pick["alerted_utc"]) + timedelta(seconds=1))
ok("...and the lane selects plays from them", len(_plays) > 0, len(_plays))
ok("every selected play is a SPREAD, never the moneyline the trigger was read on",
   all(x.get("market") == "spread" for x in _plays))
ok("every selected play carries its trigger's three-book depth, all over the floor",
   all(len(x["k12_trigger_depth"]) == 3
       and min(x["k12_trigger_depth"].values()) >= ex.K12_MIN_MONEY for x in _plays))
ok("every selected play's lead is inside 12h <= lead < 24h",
   all(ex.K12_LEAD_LO <= x["k12_lead_min"] < ex.K12_LEAD_HI for x in _plays))
ok("one play per matchup - no matchup selected twice",
   len(_plays) == len({ex.lm.game_key(x) + tuple(sorted(str(t) for t in (x.get("teams") or [])))
                       for x in _plays}), len(_plays))
ok("both the direct and the mirrored spread forms occur in the real feed",
   {x["k12_spread_source"] for x in _plays} == {"direct", "mirrored"},
   sorted({x["k12_spread_source"] for x in _plays}))

# --- 5. the window, first-print-only, dialects, and the mirrored price ------------------------
def _row(game, side, lead_min, teams=None, market="moneyline", alerted="2026-11-28T00:00:00Z",
         depth=20000, line=-2.5, label=None, best=0.5, league="NFL", date="2026-11-28"):
    st = datetime.fromisoformat(alerted.replace("Z", "+00:00")) + timedelta(minutes=lead_min)
    return {"league": league, "date": date, "market": market, "game": game, "side": side,
            "teams": teams or [side, "Other"], "line": line, "price_american": -110,
            "best_price": best, "side_label": label or f"{side} wins",
            "alerted_utc": alerted, "start_utc": st.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "book": "prophetx",
            "depth_by_book": {b: {"this_side": depth} for b in ex.K12_TRIGGER_BOOKS}}


_t0 = datetime(2026, 11, 27, 23, 0, tzinfo=timezone.utc)
_G, _T = "Chicago Bears vs Detroit Lions", ["Chicago Bears", "Detroit Lions"]
# the window: Dec 6 (Peter, "Add both") 4h inclusive, 48h EXCLUSIVE - was 12h/24h. Pinned both ways at both ends,
# and the old band's edges (719, 1440, 1441) are now inside it.
for _lead, _want in ((239, 0), (240, 1), (300, 1), (719, 1), (720, 1), (1439, 1), (1440, 1), (1441, 1),
                     (2879, 1), (2880, 0), (2881, 0), (100, 0)):
    _p, _ = ex.k12_select([_row(_G, "Detroit Lions", _lead, teams=_T),
                            _row(_G, "Detroit Lions", _lead, teams=_T, market="spread")], _t0)
    ok(f"a {_lead}-minute lead selects {_want}", len(_p) == _want, len(_p))
# first print only, and first side only - across book dialects
_early = _row(_G, "Detroit Lions", 1000, teams=_T, alerted="2026-11-28T00:00:00Z")
_dialect = _row("Chicago vs Detroit", "Detroit", 1000, teams=["Chicago", "Detroit"],
                alerted="2026-11-28T01:00:00Z")
_opp = _row(_G, "Chicago Bears", 1000, teams=_T, alerted="2026-11-28T02:00:00Z")
_spr = _row(_G, "Detroit Lions", 1000, teams=_T, market="spread")
_p, _ = ex.k12_select([_early, _dialect, _opp, _spr], _t0)
ok("one play per matchup across book dialects ('Chicago vs Detroit' == 'Chicago Bears vs Detroit Lions')",
   len(_p) == 1, len(_p))
ok("...and it is the FIRST print's side", _p and "detroit" in str(_p[0]["side"]).lower(), _p and _p[0]["side"])
# Order in the list is irrelevant - k12_select sorts by alerted_utc - so this case gives CHICAGO
# the earlier print and asserts Detroit's later one does not fire. My first version listed Chicago
# first but timestamped it later, and asserted Chicago: the code was right and the test was wrong.
_chi_first = _row(_G, "Chicago Bears", 1000, teams=_T, alerted="2026-11-27T23:30:00Z")
_det_later = _row(_G, "Detroit Lions", 1000, teams=_T, alerted="2026-11-28T01:00:00Z")
_p, _ = ex.k12_select([_det_later, _chi_first, _spr,
                        _row(_G, "Chicago Bears", 1000, teams=_T, market="spread")], _t0)
ok("first-side-only: the opposite side's later print does not fire",
   len(_p) == 1 and "chicago" in str(_p[0]["side"]).lower(), _p and _p[0]["side"])
# a matchup whose FIRST qualifying print is out of window does not become eligible later
_p, _ = ex.k12_select([_row(_G, "Detroit Lions", 200, teams=_T, alerted="2026-11-28T00:00:00Z"),
                        _row(_G, "Detroit Lions", 1000, teams=_T, alerted="2026-11-28T01:00:00Z"),
                        _spr], _t0)
ok("a matchup whose first qualifying print was out of window does not re-qualify later",
   len(_p) == 0, len(_p))
# a trigger with no spread entry is skipped, never bet as a moneyline
_p, _sk = ex.k12_select([_early], _t0)
ok("a trigger with no spread entry is skipped, never bet on the ML instead", _p == [] and _sk >= 1)
# the mirrored form: <team> -L at the COMPLEMENT price, not the other row as listed
ok("prob_to_american inverts american_to_prob", ex.prob_to_american(ex.american_to_prob(-120)) == -120
   and ex.prob_to_american(ex.american_to_prob(150)) == 150)
_mir = _row(_G, "Chicago Bears", 1000, teams=_T, market="spread", line=3.5, best=0.40,
            label="NOT Detroit Lions wins by over 3.5")
_p, _ = ex.k12_select([_early, _mir], _t0)
ok("mirrored: the play is OUR side at -L, not the other row's side",
   len(_p) == 1 and "detroit" in str(_p[0]["side"]).lower() and _p[0]["line"] == -3.5,
   _p and (_p[0]["side"], _p[0]["line"]))
ok("mirrored: priced at the complement (1 - 0.40 = 0.60 -> -150)",
   _p and _p[0]["price_american"] == ex.prob_to_american(0.60) == -150,
   _p and _p[0]["price_american"])
ok("mirrored: the source is recorded, so a fill can be audited back to the mirror",
   _p and _p[0]["k12_spread_source"] == "mirrored" and _p[0]["k12_mirrored_from"])

# --- 6. the lane's own cap, play maximum and fail-closed exposure -----------------------------
_s = dict(ex.K12)
_ulm = ex._unit_ledger_mode
ex._unit_ledger_mode = lambda: "on"   # the gate now REQUIRES it enforced; pinned at the end of this block
try:
    ex.K12.clear(); ex.K12.update({"known": False, "keys": set(), "risk": 0.0})
    ok("unknown exposure refuses (fail closed)", ex.k12_gate(200.0, "k")[0] is False)
    ex.K12.update({"known": True})
    ok("a clean lane admits one play", ex.k12_gate(200.0, "k1")[0] is True)
    ex.K12.update({"risk": ex.K12_DAILY_RISK})
    _o, _w = ex.k12_gate(200.0, "k2")
    ok("the daily risk limit refuses", _o is False and "daily risk limit" in _w, _w)
    ex.K12.update({"risk": 0.0, "keys": {f"k{i}" for i in range(ex.K12_MAX_PLAYS)}})
    _o, _w = ex.k12_gate(200.0, "new")
    ok("the play maximum refuses", _o is False and "play cap" in _w, _w)
    ex.K12.update({"risk": 0.0, "keys": set()})
    ok("zero risk refuses", ex.k12_gate(0.0, "k")[0] is False)
    ok("unreadable risk refuses", ex.k12_gate("x", "k")[0] is False)
    # In-run accumulation: lane_consume must CHARGE this lane, or two plays in one pass are both
    # measured on the run-start figure. Driven through lane_consume itself, not asserted from source.
    ex.K12.update({"risk": 0.0, "keys": set()})
    _p = {"source": "12k", "play_key": "k12|NFL|A @ B|spread|A", "game": "A @ B",
          "sport": "NFL", "bet": "A -2.5 (-110)"}
    _charged = ex.lane_consume(_p, {"live": {"lane": "12k",
                                             "order": {"status": "placed", "fills_read": True,
                                                       "filled_stake": 200.0,
                                                       "asked_stake": 200.0}}})
    ok("lane_consume charges this lane in-run", _charged == 200.0 and ex.K12["risk"] == 200.0,
       (_charged, ex.K12["risk"]))
    ok("...and consumes exactly one play slot", len(ex.K12["keys"]) == 1, ex.K12["keys"])
    ok("...so the gate now measures against it",
       "200.00 already at risk" in ex.k12_gate(ex.K12_DAILY_RISK, "other")[1],
       ex.k12_gate(ex.K12_DAILY_RISK, "other")[1])
    # Nov 28 (Peter): "add the mandatory shared-ledger precondition". DOGS has carried this since
    # 23 Nov; an independent review found 12K had none, so with the ledger off a live 12K order
    # would have been placed with NOTHING reserved on either leg - while DOGS refused. 12K routes
    # to Novig, and the home runner only claims a play's unit from the shared ledger when
    # EXEC_UNIT_LEDGER is on, so the lane needs it enforced for one budget across both systems.
    ex.K12.clear(); ex.K12.update({"known": True, "keys": set(), "risk": 0.0})
    for _m in ("off", "record"):
        ex._unit_ledger_mode = lambda _m=_m: _m
        ok(f"shared unit ledger '{_m}' (not enforced): a live 12K order is refused",
           ex.k12_gate(200.0, "z")[0] is False)
    ex._unit_ledger_mode = lambda: "on"
    ok("shared unit ledger enforced: the gate can pass", ex.k12_gate(200.0, "z")[0] is True)
finally:
    ex._unit_ledger_mode = _ulm


# --- 7. registered everywhere a lane must be, and TAKE-ONLY -----------------------------------
import registry as rg
ok("registry.LANE_PREFIX knows the lane (or row_lane returns None and every cap silently skips it)",
   rg.row_lane({"key": "k12|NFL|A @ B|spread|A", "source": "12k"}) == "12k")
ok("LANE_STATE maps it, so lane_consume charges it", ex.LANE_STATE.get("12k") == "K12")
ok("LANE_NAME maps it, so reports and notifications name it", ex.LANE_NAME.get("12k") == "12K")
ok("unit_for knows it", ex.unit_for("12k") == 200.0)
ok("the exposure snapshot reads it", 'row.get("source") == "12k"' in SRC and 'K12["known"] = True' in SRC)
ok("the snapshot stores both key spellings (item 3)",   # Dec 12: via _K = k12_state(league), so NHL keeps its own set
   'K12["keys"].add(lane_strip(row["key"]))' in SRC or '_K["keys"].add(lane_strip(row["key"]))' in SRC)
ok("there is exactly ONE dispatch branch for it", SRC.count('elif p.get("source") == "12k":') == 1)
_rg = SRC.split("_REST_LANE_GATES = ")[1].split("}")[0]
ok("RESTS: registered in _REST_LANE_GATES, with its OWN gate",
   '"12k": k12_gate' in _rg, _rg)
ok("...so an unproven lane is still refused there (the fail-closed default is intact)",
   "resting bid whose lane could not be proven" in SRC)
# The price a resting bid goes out at IS the alert's own after-fee number, with no tolerance added -
# which is this lane's price gate. Asserted at the source of the price, not from a comment.
_rb = inspect.getsource(ex.rest_bid)
ok("a resting bid is priced at the alert's after-fee number",
   'af = e.get("price_after_fee")' in _rb and "p_star = american_to_prob(int(af))" in _rb)
ok("...with no price tolerance applied on the resting path", "TOL" not in _rb)
ok("...on Novig and Kalshi only, Polymarket US blocked",
   'if b == "kalshi"' in _rb and 'elif b == "novig"' in _rb and "resting BLOCKED" in _rb)
ok("...with T-30 expiry, the shared ledger and the separate |rest claim",
   ex.REST_BEFORE_MIN == 30 and '_unit_ledger_guard(r, "rest_bid"' in _rb
   and '_pkey + "|rest"' in _rb)

# --- 8. THE PRODUCTION PATH (added after a review found the lane had none) ---------------------
# k12_select existed, was tested 66 ways, and was called by NOTHING but tests: no producer, so the
# lane selected nothing in production and flipping EXEC_12K_LIVE would have placed nothing. The
# "46 plays" replay called k12_select directly - it proved the function, not the lane.
ok("a producer exists", hasattr(ex, "k12_plays"))
ok("...and the pipeline calls it", "k12plays = k12_plays(now)" in SRC
   and "+ k12plays +" in SRC)
ok("...behind its own try/except, like every other lane", '12k unavailable' in SRC)
_pick = None
_el = sorted([x for x in FEED if ex.iso_t(x.get("alerted_utc"))], key=lambda x: ex.iso_t(x["alerted_utc"]))
_tk = []
for _x in _el:
    if not ex.k12_qualifies(_x) or any(ex.k12_same_game(_x, _t) for _t in _tk):
        continue
    _tk.append(_x)
    _a, _s2 = ex.iso_t(_x["alerted_utc"]), ex.iso_t(_x.get("start_utc"))
    if _a and _s2 and ex.K12_LEAD_LO <= (_s2 - _a).total_seconds() / 60.0 < ex.K12_LEAD_HI:
        _pick = _x
        break
_prod = ex.k12_plays(ex.iso_t(_pick["alerted_utc"]) + timedelta(seconds=1)) if _pick else []
ok("the producer yields PLAY DICTS, not feed rows", _prod and all(
   {"source", "play_key", "bet", "k12_entry", "rules", "start_utc"} <= set(x) for x in _prod), len(_prod))
ok("every play is tagged source '12k'", all(x["source"] == "12k" for x in _prod))
ok("every play_key carries the 12k| prefix", all(x["play_key"].startswith("12k|") for x in _prod))
ok("every play carries a k12_entry price - without it rest_bid refuses 'price unknown'",
   all(x["k12_entry"]["price_after_fee"] is not None for x in _prod))
# A review mutated price_after_fee AND alert_price_raw together by 15c and this file stayed 85/85:
# comparing them to each other proves nothing. The entry price must equal the price of the row
# k12_select actually chose, recomputed here from the feed.
_sel, _ = ex.k12_select(FEED, ex.iso_t(_pick["alerted_utc"]) + timedelta(seconds=1)) if _pick else ([], 0)
_by_key = {}
for _r2 in _sel:
    _pp = {"sport": _r2.get("league") or "", "game": _r2.get("game") or "",
           "bet": ex.k12_bet(_r2) or "", "start_utc": _r2.get("start_utc")}
    _by_key[ex.derive_key(_pp)] = _r2
ok("...and the entry price is the SELECTED row's own, not an anchor shifted off it",
   _prod and all(
       x["k12_entry"]["price_after_fee"] == _by_key[ex.lane_strip(x["play_key"])].get("price_american")
       for x in _prod if ex.lane_strip(x["play_key"]) in _by_key),
   [(x["k12_entry"]["price_after_fee"],
     _by_key.get(ex.lane_strip(x["play_key"]), {}).get("price_american")) for x in _prod[:3]])
ok("...and the mirrored plays carry the COMPLEMENT price, not the mirror row's own",
   all(x["k12_entry"]["price_after_fee"]
       == _by_key[ex.lane_strip(x["play_key"])].get("price_american")
       for x in _prod if x["k12_entry"]["k12_spread_source"] == "mirrored"
       and ex.lane_strip(x["play_key"]) in _by_key))

# --- 11. THE TAKE PATH'S ALERT-LINE FLOOR -----------------------------------------------------
# 12K is an ALL-SPREAD lane. Without "12k" in evaluate()'s floor tuple, floor stayed None, the
# floor_blocked check never fired, and better_halfpoints could fill at a WORSE line than the alert
# with only CAP_LINE behind it - the Nov 11 Board defect, reopened. Found by review, not by me.
_ev = inspect.getsource(ex.evaluate)
ok("the alert-line floor covers this lane on the TAKE path",
   ('"ncs", "dogs", "12k")' in _ev or '"ncs", "dogs", "12k", "bm1")' in _ev) and "floor is None and mtype in" in _ev)
ok("...and the unit_for caller covers it too (it asked for Lane 1's $300 before)",
   SRC.count('("board", "r1", "ncs", "dogs", "12k"') >= 2)   # Dec 6: prefix, so the next lane (BM1) can follow
ok("unit_for knows the lane, so the two cannot disagree",
   ex.unit_for("12k") == ex.K12_UNIT == 200.0)

# --- 12. DROPPED-NAME SWEEP (an external review found three more) ------------------------------
# Each of these was a hardcoded lane enumeration with 12K missing. None is a grep: each asserts the
# behaviour the omission changed.
ok("the per-lane run report names this lane (it placed and rested with no line before)",
   '("12k", "12K (NFL three-book ML depth)"' in SRC)
ok("a 12K push carries its lane tag (it was empty)", ex.src_tag({"source": "12k"}) == "[12K] ")
ok("lane_tag on a result names it", ex.lane_tag({"play": {"source": "12k"}, "live": {}}) == "[12K] ")
ok("12K is excluded from taken_now like every other lane, so it cannot over-block another lane",
   '("rules", "board", "r1", "lane2", "ncs", "dogs", "12k"' in SRC)   # Dec 6: prefix, BM1 follows
import reconcile_live as _rl
ok("the reconciler labels it (via the upper-case fallback, checked not assumed)",
   _rl.lane_label({"lane": "12k"}) == "12K")
ok("the spread source is recorded on the entry (it read a pre-rename key and was silently None)",
   # Dec 12: the Dec 9 Pinnacle-fair path (K12_FAIR_SRC) is a valid third source; the check is that the key is RECORDED
   {x["k12_entry"]["k12_spread_source"] for x in _prod} <= {"direct", "mirrored", ex.K12_FAIR_SRC}
   and None not in {x["k12_entry"]["k12_spread_source"] for x in _prod},
   sorted({str(x["k12_entry"]["k12_spread_source"]) for x in _prod}))
ok("the bet string names the side and its signed line",
   all(" " in x["bet"] and "(" in x["bet"] for x in _prod))
# the duplicate guards must SEE this lane's prefix, or both are blind - "two vigs for a guaranteed
# loss" in lane_strip's own words. Proved blind by a review before LANE_PREFIXES carried "12k|".
ok("12k| is registered in LANE_PREFIXES", "12k|" in ex.LANE_PREFIXES)
_k = "NFL|A @ B|spread|A"
ok("same_bet sees a 12k| key (duplicate guard)", ex.same_bet("12k|" + _k, _k) is True)
ok("opp_bet sees a 12k| key (first-side guard)",
   ex.opp_bet("12k|" + _k, "NFL|A @ B|spread|B") is True)
ok("lane_strip strips it", ex.lane_strip("12k|" + _k) == _k)

# --- 9. ELIGIBILITY FILTERS, which nothing pinned ---------------------------------------------
# A review mutated away the non-bettable-book filter and the whole suite stayed green; Polymarket
# Global is not bettable from the US and clv_std refuses to price it at all.
_base = _row(_G, "Detroit Lions", 1000, teams=_T)
_bspr = _row(_G, "Detroit Lions", 1000, teams=_T, market="spread")
for _fld, _val, _why in (("book", "polymarket", "a non-bettable book"),
                         ("artifact", True, "an artifact row"),
                         ("close_suspect", True, "a close-suspect row")):
    _p, _ = ex.k12_select([dict(_base, **{_fld: _val}), dict(_bspr, **{_fld: _val})], _t0)
    ok(f"{_why} is not selected", _p == [], _p)
ok("a game that has already started is not selected",
   ex.k12_select([_base, _bspr], datetime(2026, 11, 29, 0, 0, tzinfo=timezone.utc))[0] == [])
ok("a side matching NEITHER team yields no bet string, never a guess",
   ex.k12_bet(dict(_bspr, side="Nobody FC")) is None)

# --- 10. SAME-CITY SIDES MUST NOT CROSS -------------------------------------------------------
# A bare token intersection matched "New York Giants" to "New York Jets" on {new, york}. In a
# Giants-vs-Jets game that picked the JETS spread row for a GIANTS trigger - a live bet on the
# opposite outcome. Found by driving the helper, not by reading it.
for _a, _b in (("New York Giants", "New York Jets"), ("Los Angeles Chargers", "Los Angeles Rams"),
               ("Los Angeles C", "Los Angeles R"), ("New York G", "New York J")):
    ok(f"{_a!r} does not match {_b!r}", ex.k12_same_side(_a, _b, others=[_a]) is False)
    ok(f"...and {_a!r} still matches itself", ex.k12_same_side(_a, _a, others=[_b]) is True)
ok("dialects still match (Detroit Lions == Detroit)",
   ex.k12_same_side("Detroit Lions", "Detroit", others=["Chicago Bears"]) is True)
ok("an ambiguous tie fails CLOSED rather than guessing",
   ex.k12_same_side("New York", "New York Jets", others=["New York Giants"]) is False)
# end to end: a Giants trigger in a Giants/Jets game must never be priced from the Jets row
_GJ, _GJT = "New York Giants @ New York Jets", ["New York Giants", "New York Jets"]
_trigG = _row(_GJ, "New York Giants", 1000, teams=_GJT)
_sprJ = _row(_GJ, "New York Jets", 1000, teams=_GJT, market="spread", line=3.5,
             label="New York Jets +3.5")
_p, _ = ex.k12_select([_trigG, _sprJ], _t0)
ok("a Giants trigger is NOT priced from the Jets spread row",
   all("jets" not in str(x.get("side")).lower() for x in _p), [x.get("side") for x in _p])

# --- 11. THE RIVAL LIST PRODUCTION ACTUALLY BUILDS ---------------------------------------------
# Every dialect assertion above hand-writes `others=`, and that is exactly why the self-rival bug
# shipped green: production never passes those lists. k12_spread_play passes _k12_rivals(x, trig),
# which draws from BOTH rows - so the candidate row's own short dialect is in there. Drive the
# production list, never a curated one.
for _long, _short, _rival in (("Seattle Seahawks", "Seattle", "Kansas City"),
                              ("Detroit Lions", "Detroit", "Chicago"),
                              ("San Francisco 49ers", "San Francisco", "Las Vegas"),
                              ("Denver Broncos", "Denver", "Arizona")):
    _cand = {"teams": [_short, _rival]}
    _trg = {"side": _long, "teams": [_long, _rival + " Club"]}
    _ot = ex._k12_rivals(_cand, _trg)
    ok(f"{_short!r} is not its own rival against {_long!r}", _short not in _ot, _ot)
    ok(f"{_long!r} matches {_short!r} through the PRODUCTION rival list",
       ex.k12_same_side(_long, _short, others=_ot) is True, _ot)
    ok(f"...and the real rival {_rival!r} survives the exclusion",
       any(_rival.lower() in str(o).lower() for o in _ot), _ot)
# and the same-city pair must still BOTH survive, or the uniqueness test stops refusing
_lac = ex._k12_rivals({"teams": ["Los Angeles Chargers", "Los Angeles Rams"]},
                      {"side": "Los Angeles Rams", "teams": ["Los Angeles Rams"]})
ok("a same-city rival is NOT dropped as a dialect of our own club",
   any("chargers" in str(o).lower() for o in _lac), _lac)
ok("...so a Rams trigger still refuses the Chargers row",
   ex.k12_same_side("Los Angeles Rams", "Los Angeles Chargers", others=_lac) is False)
# end to end: a long trigger priced from a short-dialect spread row, through k12_select
_SK = "Kansas City Chiefs @ Seattle Seahawks"
_trigS = _row(_SK, "Seattle Seahawks", 1000, teams=["Seattle Seahawks", "Kansas City Chiefs"])
_sprS = _row(_SK, "Seattle", 1000, teams=["Seattle", "Kansas City"], market="spread",
             line=-2.5, label="Seattle -2.5")
_ps, _ = ex.k12_select([_trigS, _sprS], _t0)
ok("a long-dialect trigger IS priced from the short-dialect spread row", len(_ps) == 1, _ps)
ok("...on our own side", _ps and str(_ps[0].get("side")).lower().startswith("seattle"))

# --- 12. THE ANCHOR ROW: DIRECT-FIRST, EARLIEST WITHIN EACH TIER -------------------------------
# Peter settled this on 28 Nov after an independent review found `direct[0] -> direct[-1]`,
# `mir[0] -> mir[-1]` and mirror-preference all surviving the ENTIRE 222-file suite. The anchor
# sets the bet line and therefore evaluate()'s bet-only-at floor, so an unpinned anchor is a live
# price risk, not a cosmetic one. Driven through k12_select, which is the production path.
_AG, _AT = "Chicago @ Detroit", ["Detroit", "Chicago"]


def _at(mins_after):
    return (_t0 - timedelta(minutes=0)).isoformat()


_trigD = _row(_AG, "Detroit", 1000, teams=_AT)
_early = _row(_AG, "Detroit", 1000, teams=_AT, market="spread", line=2.5, label="Detroit +2.5")
_late = _row(_AG, "Detroit", 1000, teams=_AT, market="spread", line=1.5, label="Detroit +1.5")
_early["price_american"], _late["price_american"] = -108, -111
# The feed is time-ordered before k12_spread_play sees it, so "earliest" is list order here.
_sel, _ = ex.k12_select([_trigD, _early, _late], _t0)
ok("the EARLIEST direct spread row anchors the play, not the latest",
   len(_sel) == 1 and _sel[0].get("line") == 2.5 and _sel[0].get("price_american") == -108,
   [(s.get("line"), s.get("price_american")) for s in _sel])

# A mirrored row names the OTHER team in `side`; the NOT statement lives in side_label. Building
# it with the label in `side` made k12_same_side match it DIRECTLY on the token "detroit" - the
# test was wrong, not the code.
_m1 = _row(_AG, "Chicago", 1000, teams=_AT, market="spread", line=3.5,
           label="NOT Detroit wins by over 3.5")
_m2 = _row(_AG, "Chicago", 1000, teams=_AT, market="spread", line=6.5,
           label="NOT Detroit wins by over 6.5")
_m1["best_price"], _m2["best_price"] = 0.40, 0.30
_selm, _ = ex.k12_select([_trigD, _m1, _m2], _t0)
ok("with no direct row, the EARLIEST mirrored row anchors it",
   len(_selm) == 1 and _selm[0].get("line") == -3.5,
   [(s.get("line"), s.get("k12_mirrored_from")) for s in _selm])

# direct-first: a direct row wins even when a mirrored row for the same game came in EARLIER
_selp, _ = ex.k12_select([_trigD, _m1, _late], _t0)
ok("a DIRECT row is preferred over an earlier MIRRORED row (Peter, 28 Nov)",
   len(_selp) == 1 and _selp[0].get("line") == 1.5 and _selp[0].get("k12_spread_source") == "direct",
   [(s.get("line"), s.get("k12_spread_source")) for s in _selp])
ok("...and the docstring states that two-tier rule rather than a single ordering",
   "direct-first, earliest within each tier" in ex.k12_spread_play.__doc__)

# Dec 6: the widened band - constants, band labels, and the band riding into the ledger row
ok("band is 4h..48h (minutes 240..2880)", (ex.K12_LEAD_LO, ex.K12_LEAD_HI) == (240.0, 2880.0))
ok("band labels", [ex.k12_band(m) for m in (200, 240, 719, 720, 1439, 1440, 2879, 2880)] ==
   ["under 4h", "4-12h", "4-12h", "12-24h", "12-24h", "24-48h", "24-48h", "48h+"])
ok("the play and the ledger row carry the band", '"k12_band": k12_band(x.get("k12_lead_min"))' in SRC
   and '"k12_band": (p.get("k12_band") if p.get("source") == "12k" else None)' in SRC)
ok("sizing and caps unchanged by the widening", ex.K12_UNIT == 200.0 and ex.K12_MAX_PLAYS == 5
   and ex.K12_DAILY_RISK == 1200.0)

print(f"\n{len(RAN) - len(FAILED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)

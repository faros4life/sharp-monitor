#!/usr/bin/env python3
"""12K v2 (Peter, FINAL APPROVAL Dec 11 2026 4:26 PM). Pure, synthetic rows - no venue, no registry write.
Tiers $100/$200/$300 to win (flat $100 fallback), Pinnacle main spread only, 50/50 take / rest legs, take at most 10c
under fair, 6 games and $1,000 a day, $1,000 cumulative-loss pause (fail closed), original 12K off."""
import os
from datetime import datetime, timedelta, timezone

for k in ("EXEC_12K_V2", "EXEC_12K_V2_FLAT", "EXEC_12K_V2_REST_ONLY", "EXEC_12K_V2_NFL_MODE", "EXEC_12K_NHL", "EXEC_12K_PAUSED", "EXEC_12K_DAILY_RISK", "EXEC_12K_MAX_PLAYS",
          "EXEC_12K_MIN_MONEY", "EXEC_12K_V2_TAKE_TOL"):
    os.environ.pop(k, None)
# Dec 17: NHL is PAPER ONLY in production (test_12k_nhl_paper.py proves that). These checks pin the ARMED NHL bid
# mechanics so they stay correct for a restart Peter approves; they do not weaken the pause.
os.environ["EXEC_12K_NHL_PAPER"] = "off"
os.environ["EXEC_12K_DAILY_RISK"], os.environ["EXEC_12K_MAX_PLAYS"] = "1200", "5"   # the old workflow values: void in v2
import executor as ex
ex.POSITIONS_BLOCK["venues"] = []   # Dec 17: positions read OK in these order-path tests; the block itself: test_positions_block.py
ex.K12_V3 = False   # Dec 14: these pin v2's selection; v3's extra size filter has its own test (test_12k_v3.py)

NOW = datetime(2026, 12, 12, 20, 0, tzinfo=timezone.utc)
ISO = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")
OK, BAD = [], []


def ck(name, got, want):
    (OK if got == want else BAD).append(name)
    print(("  ok   " if got == want else "  FAIL ") + f"{name}: got {got!r} want {want!r}")


START = NOW + timedelta(hours=29)


def trig(k, n, p, side="Minnesota", hrs=14):
    return {"alerted_utc": ISO(NOW - timedelta(hours=hrs)), "league": "NFL", "market": "moneyline", "book": "kalshi",
            "game": "Minnesota vs New England", "side": side, "side_label": side, "teams": ["Minnesota", "New England"],
            "start_utc": ISO(START), "price_american": -223,
            "depth_by_book": {"Kalshi": {"this_side": k}, "Novig": {"this_side": n}, "ProphetX": {"this_side": p}}}


def odds(fair=(-4.5, -102)):
    g = {"lg": "NFL", "away": "Minnesota Vikings", "home": "New England Patriots", "start": ISO(START),
         "books": {"pinnacle": {"s": {"Minnesota Vikings": [-4.5, -108], "New England Patriots": [4.5, -104]}}},
         "fair": {"s": {"Minnesota Vikings": list(fair)}}}
    return {"updated_utc": ISO(NOW - timedelta(minutes=3)), "games": [g]}


print("0. switches and caps")
ck("v2 is the strategy", ex.K12_V2, True)
ck("v2 is ACTIVE (not paused); money still needs EXEC_12K_LIVE=on", (ex.K12_PAUSED, ex.K12_LIVE), (False, False))
ck("Peter's v2 caps replace the old env values ($1,000 / 6 games; $25k floor)",
   (ex.K12_DAILY_RISK, ex.K12_MAX_PLAYS, ex.K12_MIN_MONEY), (1000.0, 6, 25000.0))
ck("take tolerance 10c", ex.K12_V2_TAKE_TOL_CENTS, 10)
ck("loss stop $1,000", ex.K12_V2_LOSS_STOP, 1000.0)

print("1. tiers - the highest bar cleared on EVERY book (flat $100 after gate 1 failed; tiers still recorded)")
ck("FLAT is the default after the gate result", ex.K12_V2_FLAT, True)
ck("T3 top quarter on all three - recorded as T3, sized flat", ex.k12_tier(trig(5e6, 230e3, 90e3)), (3, 100.0))
ck("T2 median on all three - recorded as T2, sized flat", ex.k12_tier(trig(3.3e6, 124e3, 46e3)), (2, 100.0))
ck("the approved tier sizes are kept for a re-test", [u for _, _, u in ex.K12_V2_TIERS], [300.0, 200.0, 100.0])
ck("T2 bar missed on ONE book -> T1", ex.k12_tier(trig(5e6, 230e3, 45e3)), (1, 100.0))
ck("T1 $25k on Novig and ProphetX", ex.k12_tier(trig(30e3, 25e3, 25e3)), (1, 100.0))
ck("under $25k on one book -> no tier", ex.k12_tier(trig(5e6, 24999, 90e3)), (None, None))
ck("the old $12k print no longer qualifies", ex.k12_qualifies(trig(3e6, 60e3, 20e3)), False)

print("2. selection - Pinnacle main spread only, tier and unit carried")
sel, sk = ex.k12_select([trig(5e6, 230e3, 90e3)], NOW, odds())
x = sel[0] if sel else {}
ck("one play", len(sel), 1)
ck("Pinnacle's main spread at fair", (x.get("market"), x.get("line"), x.get("price_american"), x.get("book")),
   ("spread", -4.5, -102, "pinnacle"))
ck("v2 tier 3 recorded, to win $100 (flat)", (x.get("k12_v2"), x.get("k12_tier"), x.get("k12_unit")), (True, 3, 100.0))
SPR = {"alerted_utc": ISO(NOW - timedelta(hours=13)), "league": "NFL", "market": "spread", "book": "novig",
       "game": "Minnesota vs New England", "side": "Minnesota", "teams": ["Minnesota", "New England"], "line": -3.5,
       "start_utc": ISO(START), "price_american": -110}
sel, sk = ex.k12_select([trig(5e6, 230e3, 90e3), SPR], NOW, odds())
ck("a spread print is ignored (the retired path): still Pinnacle's -4.5", [s.get("line") for s in sel], [-4.5])
sel, sk = ex.k12_select([trig(5e6, 230e3, 90e3)], NOW, None)
ck("no odds screen -> no play, recorded as a miss", (sel, len(ex.K12_MISSES)), ([], 1))
sel, sk = ex.k12_select([trig(5e6, 230e3, 90e3, side="Minnesota"), trig(5e6, 230e3, 90e3, side="New England", hrs=13)],
                        NOW, odds())
ck("first print only, first side stays", [s.get("side") for s in sel], ["Minnesota"])

print("3. the play dict and the legs")
p = {"source": "12k", "k12_v2": True, "k12_tier": 3, "k12_unit": 300.0, "k12_fair": True}
ck("TAKE tolerance: 0c - Pinnacle fair or better after fees (Peter, Dec 12 take_then_rest)", ex.take_tol_cents(p, "novig"), 0)
import subprocess
_sp = subprocess.run(["python3", "-c", "import executor as ex; print(ex.take_tol_cents({'source':'12k','k12_v2':True}, 'novig'))"],
                     env=dict(os.environ, EXEC_12K_V2_NFL_MODE="split"), capture_output=True, text=True).stdout.split()
ck("split mode (the Dec 11 50/50) keeps its 10c tolerance", _sp[-1:], ["10"])
ck("retired fair path keeps 0c", ex.take_tol_cents({"source": "12k", "k12_fair": True}, "novig"), 0)
r_take, w_take = ex.live_stake(-104, 150.0)
r_rest, w_rest = ex.live_stake(-102, 150.0)
ck("take half of T3 at -104 wins $150", round(w_take, 2), 150.0)
ck("rest half of T3 at fair -102 wins $150", round(w_rest, 2), 150.0)
ck("whole position under the $1,000 day cap", r_take + r_rest < 1000.0, True)
lv = {"go": True, "k12_v2": True, "unit": 300.0, "rest_risk": r_rest, "risk": r_take,
      "order": {"status": "placed", "fills_read": True, "filled_stake": r_take}}
ex.px_live.LIVE, _rb = True, ex.REST_BOOKS
try:
    ex.REST_BOOKS = ex.REST_BOOKS or ["novig"]
    ck("REST half rests even when the TAKE half filled fully", ex.rest_wanted({"live": lv}), True)
    lv_err = dict(lv, order={"status": "error"})
    ck("no rest after a take that errored (unknown exposure)", ex.rest_wanted({"live": lv_err}), False)
finally:
    ex.REST_BOOKS = _rb
SRC = open(ex.__file__).read()
ck("rest_bid budgets the WHOLE position for a v2 play", 'float(_lv_in.get("unit")) if _lv_in.get("k12_v2")' in SRC, True)
ck("the daily cap is charged the whole position up front (split: take + rest; take_then_rest: one unit)",
   '_gate_r = (max(lr, _v2x["rest_risk"]) if _ttr else (lr + _v2x["rest_risk"])) if _v2 else lr' in SRC, True)

print("4. the $1,000 cumulative-loss pause - fail closed")
def loss(doc, now=NOW):
    ex.K12V2_PNL.clear()
    ex.K12V2_PNL["doc"] = doc
    return ex.k12v2_loss_ok(now)[0]
fresh = ISO(NOW - timedelta(minutes=30))
ck("no ledger file -> refuse", loss({"_error": "http 404"}), False)
ck("stale ledger (4h) -> refuse", loss({"pnl": 0.0, "updated_utc": ISO(NOW - timedelta(hours=4))}), False)
ck("down $999.99 -> trades", loss({"pnl": -999.99, "updated_utc": fresh}), True)
ck("down $1,000 -> PAUSED", loss({"pnl": -1000.0, "updated_utc": fresh}), False)
ck("up money -> trades", loss({"pnl": 412.5, "updated_utc": fresh}), True)
ex.K12V2_PNL.clear()

print("5. rest only (Peter, Dec 12 5:46 AM: drop the take leg) - ON by default; the lane itself stays PAUSED")
ck("rest-only is ON by default (Peter, Dec 12)", ex.K12_V2_REST_ONLY, True)
ck("...and v2 is no longer paused (Muse VERIFIED, Dec 12)", ex.K12_PAUSED, False)
ck("rest-only sizes the resting bid on the FULL unit", '_rest_r = live_stake(int(_fair_am), _U if (_rest_only or _ttr) else _U / 2.0)[0]' in SRC, True)
ck("rest-only charges the day cap the full resting risk", 'g_ok, g_why = k12_gate(_v2x["rest_risk"], lk, k12_league(p))' in SRC, True)
ck("rest-only never reaches the take block", 'if _rest_only:\n                    pass   # r["live"] already decided' in SRC, True)
ex.px_live.LIVE, _rb = True, ex.REST_BOOKS
try:
    ex.REST_BOOKS = ex.REST_BOOKS or ["novig"]
    lvr = {"go": False, "lane": "12k", "k12_rest_only": True, "k12_v2": True, "unit": 100.0, "rest_risk": 102.0,
           "why": ["12K v2 REST ONLY: no take - resting bid at Pinnacle fair, full unit"]}
    ck("rest-only play rests when a take price existed", ex.rest_wanted({"live": lvr, "books": {}, "verdict": "WOULD PLACE"}), True)
    ck("rest-only play rests when no book had the price",
       ex.rest_wanted({"live": lvr, "books": {}, "verdict": "SKIP", "reason": "price: no book"}), True)
    ck("a refused rest-only play (cap) never rests",
       ex.rest_wanted({"live": {"go": False, "lane": "12k", "why": ["12K daily risk cap"]}, "books": {},
                       "verdict": "WOULD PLACE"}), False)
    ck("rest-only play with any other skip reason does not rest",
       ex.rest_wanted({"live": lvr, "books": {}, "verdict": "SKIP", "reason": "conflict"}), False)
finally:
    ex.REST_BOOKS = _rb
import subprocess
on = subprocess.run(["python3", "-c", "import executor as ex; print(ex.K12_V2_REST_ONLY, ex.K12_PAUSED)"],
                    env=dict(os.environ, EXEC_12K_V2_REST_ONLY="on"), capture_output=True, text=True).stdout.split()
ck("EXEC_12K_V2_REST_ONLY=on turns it on (v2 active, not paused)", on[-2:], ["True", "False"])
off = subprocess.run(["python3", "-c", "import executor as ex; print(ex.K12_V2_REST_ONLY)"],
                     env=dict(os.environ, EXEC_12K_V2_REST_ONLY="off"), capture_output=True, text=True).stdout.split()
ck("EXEC_12K_V2_REST_ONLY=off restores the 50/50 take+rest", off[-1:], ["False"])

print("6. NHL on the same engine (Peter, Dec 12 6:01 AM: 'Add nhl not paper only') - own caps, own loss stop")
def ntrig(side="Montreal Canadiens", hrs=10, market="moneyline", depth=None):
    return {"alerted_utc": ISO(NOW - timedelta(hours=hrs)), "league": "NHL", "market": market, "book": "novig",
            "game": "Montreal Canadiens vs Columbus Blue Jackets", "side": side, "side_label": side,
            "teams": ["Montreal Canadiens", "Columbus Blue Jackets"], "start_utc": ISO(START), "price_american": -125,
            "depth_by_book": depth or {"Novig": {"this_side": 4000}}}
def nodds():
    g = {"lg": "NHL", "away": "Montreal Canadiens", "home": "Columbus Blue Jackets", "start": ISO(START),
         "books": {"pinnacle": {"s": {"Montreal Canadiens": [-1.5, 203], "Columbus Blue Jackets": [1.5, -242]}}},
         "fair": {"s": {"Montreal Canadiens": [-1.5, 214]}}}
    return {"updated_utc": ISO(NOW - timedelta(minutes=3)), "games": [g]}
ck("NHL is ON by default", ex.K12_NHL, True)
ck("any NHL moneyline money alert qualifies (no size bar)", ex.k12_qualifies(ntrig()), True)
ck("an NHL spread or total print does not trigger", ex.k12_qualifies(ntrig(market="spread")), False)
ck("NHL has no tier: tier 0, $100 to win", ex.k12_tier(ntrig()), (0, 100.0))
ck("NFL still needs $25k on every book", ex.k12_qualifies(trig(5e6, 24999, 90e3)), False)
nsel, _ = ex.k12_select([ntrig()], NOW, nodds())
ck("NHL play = the money's side of Pinnacle's main puck line at fair",
   [(x["league"], x["side"], x["market"], x["line"], x["price_american"], x["k12_unit"], x["k12_tier"]) for x in nsel],
   [("NHL", "Montreal Canadiens", "spread", -1.5, 214, 100.0, 0)])
nsel2, _ = ex.k12_select([ntrig(), ntrig(side="Columbus Blue Jackets", hrs=9)], NOW, nodds())
ck("NHL: first alert per game, first side only", len(nsel2), 1)
ck("NHL first print outside 4-48h is not played", ex.k12_select([ntrig(hrs=-26)], NOW, nodds())[0], [])
nm, _ = ex.k12_select([ntrig()], NOW, odds())   # an NFL-only screen: no Pinnacle puck line -> a MISS, never a guess
ck("no Pinnacle puck line on the screen -> no NHL play", nm, [])
ck("league of a ledger key", (ex.k12_league("12k|NHL|2026-12-13|x"), ex.k12_league("NFL|2026-12-13|x")), ("NHL", "NFL"))
ck("NHL plays are tagged [12K v2 NHL]", ex.src_tag({"source": "12k", "k12_v2": True, "sport": "NHL"}), "[12K v2 NHL] ")
ck("NFL alerts show the tier (Peter, Dec 12)", ex.src_tag({"source": "12k", "k12_v2": True, "sport": "NFL", "k12_tier": 2}), "[12K v2 NFL T2] ")
_r = {"play": {"source": "12k", "k12_v2": True, "sport": "NFL", "k12_tier": 3, "play_key": "12k|NFL|x"}, "live": {}}
ck("fill and resting messages show the tier too", ex.lane_tag(_r), "[12K v2 NFL T3] ")
ck("...and NHL ones say NHL", ex.lane_tag({"play": {"source": "12k", "k12_v2": True, "sport": "NHL", "play_key": "12k|NHL|x"}, "live": {}}), "[12K v2 NHL] ")
_um = ex._unit_ledger_mode
try:
    ex._unit_ledger_mode = lambda: "on"
    # k12_gate checks the loss tracker against the REAL clock, so its fixture is stamped from the real clock too
    # (stamped from the fixed NOW it read 8h stale after 11 PM ET and the gate correctly refused - the test, not the code)
    _real_fresh = ISO(datetime.now(timezone.utc) - timedelta(minutes=30))
    ex.K12V2_PNL.clear(); ex.K12V2_PNL["doc"] = {"pnl": 0.0, "pnl_by_league": {"NFL": 0.0, "NHL": 0.0}, "updated_utc": _real_fresh}
    ex.K12.update(risk=1000.0, keys={f"k{i}" for i in range(6)}, known=True)
    ex.K12N.update(risk=0.0, keys=set(), known=True)
    ck("NFL at its caps does not block NHL (separate caps)", (ex.k12_gate(102.0, "n1", "NFL")[0], ex.k12_gate(102.0, "n1", "NHL")[0]), (False, True))
    ex.K12.update(risk=0.0, keys=set()); ex.K12N.update(risk=1950.0, keys={"a"})   # Dec 12, 12:42 PM: NHL $2,000
    ck("NHL's own $2,000 day cap", (ex.k12_gate(102.0, "n2", "NHL")[0], ex.k12_gate(102.0, "n2", "NFL")[0]), (False, True))
    ex.K12N.update(risk=950.0, keys={"a"})
    ck("NHL at $950 still bids (its limit is $2,000, not NFL's $1,000)", ex.k12_gate(102.0, "n2", "NHL")[0], True)
    ex.K12.update(risk=950.0, keys=set())
    ck("NFL keeps $1,000", ex.k12_gate(102.0, "n2", "NFL")[0], False)
    ex.K12.update(risk=0.0, keys=set())
    ex.K12N.update(risk=0.0, keys={f"k{i}" for i in range(15)})   # Dec 12, 12:33 PM (Peter: "Make it 15")
    ck("NHL's own 15-game cap", ex.k12_gate(102.0, "n3", "NHL")[0], False)
    ex.K12N.update(risk=0.0, keys=set(), known=False)
    ck("NHL exposure unknown -> NHL refuses", ex.k12_gate(102.0, "n4", "NHL")[0], False)
    ex.K12N["known"] = True
    def lossl(doc, lg):
        ex.K12V2_PNL.clear(); ex.K12V2_PNL["doc"] = doc
        return ex.k12v2_loss_ok(NOW, lg)[0]
    ck("NFL down $1,000 stops NFL only", (lossl({"pnl": -1000.0, "pnl_by_league": {"NFL": -1000.0, "NHL": 0.0}, "updated_utc": fresh}, "NFL"),
                                          lossl({"pnl": -1000.0, "pnl_by_league": {"NFL": -1000.0, "NHL": 0.0}, "updated_utc": fresh}, "NHL")), (False, True))
    ck("NHL down $1,000 stops NHL only", (lossl({"pnl": -1000.0, "pnl_by_league": {"NFL": 0.0, "NHL": -1000.0}, "updated_utc": fresh}, "NHL"),
                                          lossl({"pnl": -1000.0, "pnl_by_league": {"NFL": 0.0, "NHL": -1000.0}, "updated_utc": fresh}, "NFL")), (False, True))
    ck("ledger not split yet -> NHL refuses, NFL reads the total", (lossl({"pnl": 0.0, "updated_utc": fresh}, "NHL"),
                                                                    lossl({"pnl": 0.0, "updated_utc": fresh}, "NFL")), (False, True))
    ck("split ledger missing the NHL line -> NHL refuses", lossl({"pnl": 0.0, "pnl_by_league": {"NFL": 0.0}, "updated_utc": fresh}, "NHL"), False)
    # in-run charging: an NHL play charges NHL's caps, not NFL's
    ex.K12.update(risk=0.0, keys=set(), known=True); ex.K12N.update(risk=0.0, keys=set(), known=True)
    _pl = {"source": "12k", "sport": "NHL", "play_key": "12k|NHL|2026-12-13|Montreal Canadiens vs Columbus Blue Jackets|x",
           "game": "Montreal Canadiens vs Columbus Blue Jackets", "bet": "Montreal Canadiens -1.5 (+214)", "start_utc": ISO(START)}
    _amt = ex.lane_consume(_pl, {"live": {"rest": {"status": "placed", "asked_stake": 46.73, "book": "novig"}}})
    ck("an NHL resting bid charges K12N, never K12", (round(ex.K12N["risk"], 2) > 0, ex.K12["risk"]), (True, 0.0))
finally:
    ex._unit_ledger_mode = _um
    ex.K12V2_PNL.clear()
    ex.K12.update(risk=0.0, keys=set(), known=False); ex.K12N.update(risk=0.0, keys=set(), known=False)
offn = subprocess.run(["python3", "-c", "import executor as ex; print(ex.K12_NHL, ex.k12_qualifies({'league':'NHL','market':'moneyline','price_american':-120}))"],
                      env=dict(os.environ, EXEC_12K_NHL="off"), capture_output=True, text=True).stdout.split()
ck("EXEC_12K_NHL=off -> NHL never triggers", offn[-2:], ["False", "False"])
ck("NHL rides the same switch: v2 active", ex.K12_PAUSED, False)
_orig = subprocess.run(["python3", "-c", "import executor as ex; print(ex.K12_PAUSED, ex.K12_LIVE)"],
                       env=dict(os.environ, EXEC_12K_V2="off", EXEC_12K_LIVE="on"), capture_output=True, text=True).stdout.split()
ck("the ORIGINAL 12K stays disabled: v2 off -> paused even with EXEC_12K_LIVE=on", _orig[-2:], ["True", "False"])
_live = subprocess.run(["python3", "-c", "import executor as ex; print(ex.K12_PAUSED, ex.K12_LIVE)"],
                       env=dict(os.environ, EXEC_12K_LIVE="on"), capture_output=True, text=True).stdout.split()
ck("v2 with EXEC_12K_LIVE=on (production) -> LIVE", _live[-2:], ["False", "True"])

print("7. fresh Pinnacle quote at the bid (Peter, Dec 12 pre-launch)")
ck("max quote age at the moment of the bid = 10 minutes", ex.K12_FAIR_MAX_AGE_AT_BID_MIN, 10.0)
ck("the selected play carries when its Pinnacle quote was read", [x.get("k12_fair_utc") for x in nsel], [nodds()["updated_utc"]])
ck("...and the play dict passes it to the bid", '"k12_fair_utc": x.get("k12_fair_utc")}' in SRC, True)
ck("the quote age is checked before any 12K gate is asked",
   SRC.index("> K12_FAIR_MAX_AGE_AT_BID_MIN") < SRC.index('g_ok, g_why = k12_gate(_v2x["rest_risk"], lk, k12_league(p))'), True)
ck("an unreadable quote time refuses too", "if _v2 and not why and (not _fq or" in SRC, True)

print("8. NFL take_then_rest (Peter, Dec 12 7:05 AM) - take at fair or better after fees, rest the unfilled balance")
ck("NFL mode default = take_then_rest", ex.K12_V2_NFL_MODE, "take_then_rest")
r_full, w_full = ex.live_stake(-102, 100.0)
lvt = {"go": True, "k12_v2": True, "k12_ttr": True, "unit": 100.0, "rest_risk": r_full, "risk": r_full}
ex.px_live.LIVE, _rb = True, ex.REST_BOOKS
try:
    ex.REST_BOOKS = ex.REST_BOOKS or ["novig"]
    full = dict(lvt, order={"status": "placed", "fills_read": True, "filled_stake": r_full})
    ck("take filled the whole unit -> nothing rests (no duplicate exposure)", ex.rest_wanted({"live": full}), False)
    none = dict(lvt, order={"status": "placed", "fills_read": True, "filled_stake": 0.0})
    ck("take filled nothing -> the whole unit rests", ex.rest_wanted({"live": none}), True)
    part = dict(lvt, order={"status": "placed", "fills_read": True, "filled_stake": 40.0})
    ck("partial take -> rests", ex.rest_wanted({"live": part}), True)
    ck("...only the unfilled balance", round(part.get("rest_risk"), 2), round(r_full - 40.0, 2))
    run = dict(lvt, order={"status": "placed", "sent_to_runner": True, "asked_stake": r_full})
    ck("take sent to the home runner (fill unknown) -> counted as filled, nothing rests", ex.rest_wanted({"live": run}), False)
    ck("take errored -> nothing rests", ex.rest_wanted({"live": dict(lvt, order={"status": "error"})}), False)
    nogo = dict({"go": False, "lane": "12k", "why": ["no live book has the alert number or better"]}, k12_v2=True, k12_ttr=True,
                unit=100.0, rest_risk=r_full)
    ck("no book at fair or better -> the whole unit rests at fair", ex.rest_wanted({"live": nogo, "books": {}, "verdict": "WOULD PLACE"}), True)
finally:
    ex.REST_BOOKS = _rb
ck("take_then_rest takes the WHOLE unit, not half", 'live_stake(lc["shown"], (_U if _ttr else _U / 2.0) if _v2 else K12_UNIT)' in SRC, True)
ck("...and the cap is charged ONE unit (the larger of take risk and the unit at fair), not take + rest",
   '(max(lr, _v2x["rest_risk"]) if _ttr else (lr + _v2x["rest_risk"]))' in SRC, True)
ck("NHL stays resting-only whatever the NFL mode", '_rest_only = _v2 and ((_nhl and K12_V2_REST_ONLY) or (not _nhl and K12_V2_NFL_MODE == "rest_only"))' in SRC, True)
ck("a resting bid checks 12K caps for ITS league (NHL bids were checked on NFL's caps)",
   '_lgate(risk, derive_key(p) or (p or {}).get("play_key"), k12_league(p)) if _lgate is k12_gate' in SRC, True)
ck("the fresh-quote rule covers takes as well as bids",
   SRC.index("at the order \"") > 0 if False else ("nothing placed this run, re-priced next run" in SRC), True)

print("9. NFL resting bids 1 cent under fair (Peter, Dec 12 10:29 AM 'Give nfl 1 cent'); NHL and the take stay at fair")
ck("NFL bid offset = 0 cents (Dec 14, 12K v3: rest at exactly fair)", ex.K12_V2_NFL_BID_CENTS, 0)
_posted = {}
_sv = (ex.registry, ex.committed_risk, ex.live_guards, ex.journal_latch_why, ex.rest_pre_alert, ex.rest_revalidate,
       ex._unit_ledger_mode, ex._unit_ledger_guard, ex._unit_ledger_consume, dict(ex.K12), dict(ex.K12N),
       ex.book_live.novig_place, ex.book_live.kalshi_place, ex.tg, ex.push, ex.gmail, ex.px_live.LIVE, ex.REST_BOOKS,
       ex.k12v2_loss_ok)
try:
    ex.px_live.LIVE, ex.REST_BOOKS = True, ("novig",)
    ex.registry = type("R", (), {"enabled": staticmethod(lambda: True), "submission_held": staticmethod(lambda k: None),
                                 "claim_submission": staticmethod(lambda k, c: True),
                                 "release_submission": staticmethod(lambda k, c: True)})
    ex.committed_risk = lambda k: (0.0, None)
    ex.live_guards = lambda: (True, "")
    ex.journal_latch_why = lambda: None
    ex.rest_pre_alert = lambda *a, **k: True
    ex._unit_ledger_mode = lambda: "on"
    ex._unit_ledger_guard = lambda *a, **k: None
    ex._unit_ledger_consume = lambda *a, **k: None
    ex.rest_revalidate = lambda r, b, ln: (True, "", (r.get("books") or {}).get(b) or {})
    ex.k12v2_loss_ok = lambda now=None, league="NFL": (True, "ok")
    ex.tg = ex.push = ex.gmail = (lambda *a, **k: None)
    ex.book_live.novig_place = lambda oid, c, q, note, ms, key: (_posted.__setitem__("novig", c), {"status": "placed"})[1]
    ex.K12.update(known=True, keys=set(), risk=0.0); ex.K12N.update(known=True, keys=set(), risk=0.0)
    _far = ISO(datetime.now(timezone.utc) + timedelta(days=2))   # Dec 14: was NOW+2d = a fixed Dec 14 20:00 start - a time bomb that expired today
    _grid = [{"price": round(0.30 + i * 0.005, 3)} for i in range(100)]   # a fine Novig grid, so 1c can show
    def _bid(sport, am, line):
        _posted.clear()
        play = {"source": "12k", "sport": sport, "k12_v2": True, "play_key": f"12k|{sport}|g|s",
                "game": "A @ B", "bet": f"B {line:+g} ({am:+d})", "start_utc": _far}
        lv = {"go": False, "lane": "12k", "k12_v2": True, "unit": 100.0, "k12_ttr": sport == "NFL",
              "k12_rest_only": sport == "NHL", "rest_risk": ex.live_stake(am, 100.0)[0],
              "why": ["no live book has the alert number or better"]}
        r = {"play": play, "verdict": "WOULD PLACE", "reason": None, "live": lv,
             "entry": {"price_after_fee": am, "line": line},
             "books": {"novig": {"status": "ok", "exact_line": True, "line": line, "alert_line": line, "am": am,
                                 "outcome_id": "o1", "buy_levels": _grid}}}
        ex.rest_bid(r)
        return _posted.get("novig")
    for am in (-110, -102, 105, 154):
        pf = ex.american_to_prob(am)
        cn, ch = _bid("NFL", am, -3.0), _bid("NHL", am, -1.5)
        ck(f"NFL {am:+d}: bid at fair or better (Dec 14: 0c)", cn is not None and cn <= pf + 1e-9, True)
        ck(f"NHL {am:+d}: bid stays at fair or better", ch is not None and ch <= pf + 1e-9, True)
finally:
    (ex.registry, ex.committed_risk, ex.live_guards, ex.journal_latch_why, ex.rest_pre_alert, ex.rest_revalidate,
     ex._unit_ledger_mode, ex._unit_ledger_guard, ex._unit_ledger_consume, _k, _kn,
     ex.book_live.novig_place, ex.book_live.kalshi_place, ex.tg, ex.push, ex.gmail, ex.px_live.LIVE, ex.REST_BOOKS,
     ex.k12v2_loss_ok) = _sv
    ex.K12.clear(); ex.K12.update(_k); ex.K12N.clear(); ex.K12N.update(_kn)
ck("the NFL TAKE keeps zero tolerance", ex.take_tol_cents({"source": "12k", "k12_v2": True, "sport": "NFL"}, "novig"), 0)
ck("the stake is still sized at fair (the cap was charged at fair)",
   "risk, _ = live_stake(int(af), _rb_unit)" in SRC, True)

print(f"\n{len(OK)} passed, {len(BAD)} failed")
raise SystemExit(1 if BAD else 0)

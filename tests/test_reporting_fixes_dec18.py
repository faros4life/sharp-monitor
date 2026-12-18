"""Dec 18, 2026 (Peter: "Complete the outstanding reporting fixes"). REPORTING ONLY - no gate, stake or route changes.

1. rest_bid's off-line refusals name Novig's own line (book_check stores it as "novig_line"), never "None".
2. lane health: "N qualifying today: P placed, S qualified but not placed (top reason)" where readable,
   "placed/skipped unknown" where not, ZERO QUALIFYING TRIGGERS only for a true 0.
3. The 12K unit shown in the header / lane table is the current version's $100, not the legacy K12_UNIT $200.
(4, steam_paper pre/post-signal depth, is in tests/test_steam_nfl_overs.py.)"""
import inspect
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import executor as ex  # noqa: E402
import lane_watch as lw  # noqa: E402
import lane_health as lh  # noqa: E402

P = F = 0


def ck(name, cond, detail=""):
    global P, F
    if cond:
        P += 1
    else:
        F += 1
        print(f"FAIL {name} {detail}")


# ------------------------------------------------------------------ 1. Novig refusal names Novig's line
nv = {"status": "ok", "exact_line": False, "novig_line": -3.5, "alert_line": -3}
ck("1 venue line falls back to novig_line", ex._venue_line(nv) == -3.5)
ck("1 'line' still wins when present", ex._venue_line({"line": -2.5, "novig_line": -3.5}) == -2.5)
ck("1 line 0 is a line, not missing", ex._venue_line({"line": 0, "novig_line": -3.5}) == 0)
ck("1 empty / None is None", ex._venue_line({}) is None and ex._venue_line(None) is None)
src = inspect.getsource(ex.rest_bid)
msg1 = (f"Novig: has the game at {ex._venue_line(nv)}, not our {nv.get('alert_line')} "
        f"- no resting bid at a different number")
ck("1 the Novig reason reads -3.5, not None", "-3.5" in msg1 and "None" not in msg1, msg1)
ck("1 both rest_bid refusals read the venue line through _venue_line",
   src.count("has the game at {_venue_line(x)}") == 1 and '_bl, _al = _venue_line(x), x.get("alert_line")' in src)
ck("1 no refusal reads x.get('line') bare any more", "has the game at {x.get('line')}" not in src)
ck("1 gates unchanged", 'if x and x.get("status") == "ok" and not x.get("exact_line"):' in src
   and '        if not x.get("exact_line"):' in src and 'if x.get("status") != "ok":' in src)

# ------------------------------------------------------------------ 2. qualified-but-not-placed vs zero
trigs = {
    "LANE 1": [{"lane": "rules", "alert_utc": "t1", "game": "A vs B", "bet": "A -3"},
               {"lane": "rules", "alert_utc": "t2", "game": "C vs D", "bet": "C -1"},
               {"lane": "rules", "alert_utc": "t3", "game": "E vs F", "bet": "E +2"}],
    "12K": [{"lane": "12k", "alert_utc": "k1", "game": "Buffalo Bills vs New England Patriots", "bet": "Buffalo -3"}],
    "BOARD V4": [],
    "BM1": [{"lane": "bm1", "alert_utc": "b1", "game": "G vs H", "status": "to_bot", "flag_key": "NBA|G vs H|side|G"},
            {"lane": "bm1", "alert_utc": "b2", "game": "I vs J", "status": "held_other_side", "flag_key": "NBA|I vs J|side|I"},
            {"lane": "bm1", "alert_utc": "b3", "game": "K vs L", "status": "to_bot", "flag_key": "NBA|K vs L|side|K"}],
    "HR1": [{"lane": "hr1", "alert_utc": "h1", "game": "M vs N"}],
}
dec = {"a": {"lane": "rules", "alert_utc": "t1", "game": "A vs B", "kind": "placed", "why": "order 1", "utc": "1"},
       "b": {"lane": "rules", "alert_utc": "t2", "game": "C vs D", "kind": "refused", "why": "no_price: stake $300 too big", "utc": "1"},
       "c": {"lane": "12k", "alert_utc": "other", "game": "Buffalo Bills vs New England Patriots", "kind": "refused",
             "why": "rest refused: Novig: has the game at -3.5, not our -3", "utc": "2"}}
bm1 = {"NBA|K vs L|side|K": {"kind": "none", "why": "no venue at fair", "utc": "1"}}
orders = [{"play_key": "bm1|NBA|G vs H|side|G", "game": "G vs H"}]
oc = lw.qualifying_outcomes(trigs, dec, bm1, orders)
ck("2 Lane 1: 1 placed, 1 not placed, 1 with no outcome", oc["LANE 1"] == {
    "placed": 1, "not_placed": 1, "no_outcome": 1, "top_reason": "refused: no_price: stake $- too big"}, oc["LANE 1"])
ck("2 12K matched on the game (its decision is keyed by the play)", oc["12K"]["not_placed"] == 1 and oc["12K"]["placed"] == 0)
ck("2 BM1: order by flag key = placed; held = not placed; decision line = not placed",
   (oc["BM1"]["placed"], oc["BM1"]["not_placed"], oc["BM1"]["no_outcome"]) == (1, 2, 0), oc["BM1"])
ck("2 HR1 is manual - unknown, never zero", oc["HR1"] is None)
t = lw.qualifying_text(3, oc["LANE 1"])
ck("2 text: N qualifying: P placed, S qualified but not placed (reason)",
   t.startswith("3 qualifying today: 1 placed, 1 qualified but not placed (top reason: refused:")
   and "1 with no recorded outcome yet" in t and "$300" not in t, t)
ck("2 zero only for a true 0", lw.qualifying_text(0, None) == "ZERO QUALIFYING TRIGGERS today (a real zero)")
ck("2 qualified but nothing placed is NOT zero", "ZERO" not in lw.qualifying_text(1, oc["12K"])
   and "0 placed, 1 qualified but not placed" in lw.qualifying_text(1, oc["12K"]))
ck("2 unreadable store -> placed/skipped unknown, no zero printed",
   lw.qualifying_text(2, None) == "2 qualifying today: placed/skipped unknown")
unk = lw.qualifying_outcomes(trigs, None, bm1, orders)
ck("2 decisions unreadable -> every decision lane unknown", unk["LANE 1"] is None and unk["12K"] is None)
ck("2 registry unreadable -> every lane unknown", all(v is None for v in lw.qualifying_outcomes(trigs, dec, bm1, None).values()))
ck("2 BM1 decision file unreadable -> BM1 unknown", lw.qualifying_outcomes(trigs, dec, None, orders)["BM1"] is None)
ck("2 count unknown stays unknown", lw.qualifying_text(None, None) == "qualifying count unknown")
ck("2 qualifying_today counts = qualifying_triggers lengths",
   "def qualifying_today" in inspect.getsource(lw) and
   "len(v) for lane, v in qualifying_triggers(now).items()" in inspect.getsource(lw.qualifying_today))
from datetime import datetime, timezone  # noqa: E402
NOW = datetime(2026, 12, 18, 18, 0, tzinfo=timezone.utc)
a = {"LANE 1": {"state": lh.VERIFIED, "causes": [], "paper": []}, "12K": {"state": lh.VERIFIED, "causes": [], "paper": []},
     "BOARD V4": {"state": lh.VERIFIED, "causes": [], "paper": []}}
lines = lh.summary(a, {"LANE 1": 3, "12K": 1, "BOARD V4": 0}, {}, NOW, {"qual_outcomes": oc})
ck("2 lane_health prints the split", any(l.startswith("LANE 1: VERIFIED WORKING - 3 qualifying today: 1 placed") for l in lines), lines)
ck("2 lane_health: 12K qualified-but-skipped is not ZERO",
   any(l.startswith("12K: VERIFIED WORKING - 1 qualifying today: 0 placed, 1 qualified but not placed") for l in lines), lines)
ck("2 lane_health: true 0 still ZERO", any(l.startswith("BOARD V4: VERIFIED WORKING - ZERO QUALIFYING") for l in lines), lines)
lines = lh.summary(a, {"LANE 1": 3}, {}, NOW, None)
ck("2 lane_health with no outcome evidence says unknown",
   any(l.startswith("LANE 1: VERIFIED WORKING - 3 qualifying today: placed/skipped unknown") for l in lines), lines)

# ------------------------------------------------------------------ 3. 12K display unit
ck("3 legacy constant unchanged", ex.K12_UNIT == 200.0)
ck("3 unit_for unchanged", ex.unit_for("12k") == ex.K12_UNIT)
saved = (ex.K12_V2, ex.K12_V2_FLAT)
try:
    ex.K12_V2, ex.K12_V2_FLAT = True, True
    ck("3 v2/v3 flat shows $100", ex.k12_display_unit() == (100.0, "$100"))
    rep = ex.lane_report([])
    l12 = [l for l in rep.splitlines() if l.strip().startswith("12K")][0]
    ck("3 lane table shows $100 for 12K", "| unit $100 |" in l12 and "$200" not in l12, l12)
    ex.K12_V2_FLAT = False
    ck("3 tier gradient labelled by tier", ex.k12_display_unit() == (100.0, "$100/200/300 by tier"), ex.k12_display_unit())
    ex.K12_V2 = False
    ck("3 original 12K still shows its own $200", ex.k12_display_unit() == (200.0, "$200"))
finally:
    ex.K12_V2, ex.K12_V2_FLAT = saved
hsrc = inspect.getsource(ex)
ck("3 header uses the display unit, not K12_UNIT", '("12K", K12_LIVE, k12_display_unit()[0])' in hsrc
   and '("12K", K12_LIVE, K12_UNIT)' not in hsrc and "12K {k12_display_unit()[1]}" in hsrc)
ck("3 lane table tuple uses the display unit", '"12K (NFL three-book ML depth)", k12_display_unit()[0]' in hsrc)

print(f"test_reporting_fixes_dec18: {P} passed, {F} failed")
sys.exit(1 if F else 0)

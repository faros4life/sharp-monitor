"""Dec 4: the two edge tests read observed Pinnacle only, no fees in the lead test, maker fees in the post test,
and the post test is restricted to the venues Peter can post on."""
import post_sim as ps, lead_lag as ll
assert ps.POST == ["novig.us", "kalshi"], ps.POST          # Peter, Dec 4: Novig and Kalshi only
for src in (open("lead_lag.py").read(), open("post_sim.py").read()):
    assert "half_point_value(" not in src and "fr.fair(" not in src   # observed Pinnacle only, no conversion
assert "maker=True" in open("post_sim.py").read()
assert "hardrockbet" not in ll.VENUES and ll.HR == "hardrockbet"
# a fill is only counted when the venue's own quote reaches our bid
class Q:
    def __init__(s, pts): s.s = pts
assert "if vs.s[i][1] >= bid" in open("post_sim.py").read()
print("ok")
# Dec 5: the openers test - observed Pinnacle close only, taker fees, both-halves bar, real opener lead required
od = open("open_drift.py").read()
assert "maker=False" in od and "half_point_value(" not in od and "POSITIVE IN BOTH" in od
import open_drift as odm
assert odm.MIN_LEAD_H >= 6
print("ok open_drift")
# Dec 5: the tradeable lead test - reverse control present, first-trigger-only, taker fees, observed close only
lb = open("lead_bet.py").read()
assert "REVERSE CONTROL" in lb and "first trigger only" in lb and "maker=False" in lb and "half_point_value(" not in lb
import lead_bet as lbm
assert lbm.HR == "hardrockbet" and lbm.HR not in lbm.VEN
print("ok lead_bet")
# Dec 5: the arb scan - taker fees on BOTH sides, same number only, one venue on both sides is never an arb
a_ = open("arb_scan.py").read()
assert "maker=False" in a_ and "both sides on ONE venue is never an arb" in a_ and "half_point_value(" not in a_
print("ok arb_scan")

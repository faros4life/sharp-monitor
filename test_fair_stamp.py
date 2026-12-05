"""Dec 4: fill fair stamp - record only, observed basis only when Pinnacle is on our exact line."""
import executor as ex
pc = {"pin_line": -2.5, "fair_am": 105, "age_s": 30, "ok": True}
s = ex.fair_stamp({"pin": pc, "am": 104, "line": -2.5})
assert s["fair_basis"] == "observed" and s["fair_price_at_fill"] == 105, s
assert -1.0 < s["pct_vs_fair"] < 0, s                 # +104 vs fair +105 = about -0.5%
s = ex.fair_stamp({"pin": pc, "am": -108, "line": -1.5})
assert s["fair_basis"] == "none" and s["pct_vs_fair"] is None, s   # other line: no converted figure
s = ex.fair_stamp({"pin": pc, "am": 104, "line": -2.5, "order": {"avg_price": 110}})
assert s["fill_price"] == 110 and s["pct_vs_fair"] > 2, s          # the fill price, when known, is what is stamped
assert ex.fair_stamp({"pin": {"why": "game not on Pinnacle"}, "am": 104, "line": 3})["fair_basis"] == "none"
assert ex.fair_stamp(None)["fair_basis"] == "none"
# record only: no decision path reads it
src = open("executor.py").read()
assert src.count("fair_stamp(") == 2, src.count("fair_stamp(")   # the definition and the ledger field only
print("ok")

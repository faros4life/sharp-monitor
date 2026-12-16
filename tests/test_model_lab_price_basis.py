"""Dec 16: Model Lab marks each close as VERIFIED (Pinnacle's own quote at that line) or MODELLED (converted from the
main line), and reports the two apart."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import model_lab as M
c = [{"line": 220.5, "pa": 0.5, "lim": 5, "mid": 1}]
assert M.close_p(c, "totals", 220.5, True, "NBA") == 0.5 and M.CLOSE_SRC[0] == "exact"
assert M.close_p(c, "totals", 221.5, True, "NBA") is not None and M.CLOSE_SRC[0] == "modelled"
assert M.close_p(c, "moneyline", 1.5, True, "NHL") is None and M.CLOSE_SRC[0] is None
out = "\n".join(M.price_basis([{"typ": "totals", "close_src": "exact", "clv": 1.0, "res": "W", "u": 0.9,
                                "pick_src": "normal-curve model (SD table)"},
                               {"typ": "all-unders", "close_src": "modelled", "clv": -1.0, "res": "L", "u": -1.0}]))
assert "close VERIFIED 1" in out and "close MODELLED 1" in out and "normal-curve model (NFL/NCAAF): 1" in out, out
print("test_model_lab_price_basis: OK")

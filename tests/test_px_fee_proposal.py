"""Dec 16: the ProphetX fee proposal is OFF by default (live pricing unchanged) and, when switched on, reproduces the three
fees on ProphetX's own settled record."""
import os, sys, importlib
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.pop("EXEC_PX_FEE_MODEL", None)
import exchange_lag as el
assert el.PX_FEE_MODEL == "gains2"
assert abs(el.eff("prophetx", 1.9091, league="NBA") - (1 + 0.9091 * 0.98)) < 1e-9, "default = current model"
os.environ["EXEC_PX_FEE_MODEL"] = "actual"
el = importlib.reload(el)
for am, stake, fee in ((-110, 30.11, 0.36), (-113, 339.0, 3.98), (104, 100.0, 1.27)):
    d = 1 + (am / 100 if am > 0 else 100 / -am)
    nd = el.eff("prophetx", d, league="NBA")
    implied_fee = stake * d / nd - stake          # extra cost per the same payout
    assert abs(implied_fee - fee) < 0.02, (am, implied_fee, fee)
os.environ.pop("EXEC_PX_FEE_MODEL")
print("test_px_fee_proposal: OK")

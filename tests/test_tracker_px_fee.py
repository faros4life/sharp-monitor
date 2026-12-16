"""Dec 16: the tracker's settled ProphetX P&L follows the venue's actual schedule (executed_clv.PX_FEE_FROM):
2% of gains before it (wallet Fees rows; per-trade fee is 0), ProphetX's own per-trade fee from it, win or lose."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import tracker_build as tb
f = tb.px_settled_profit
# Muse's three settled samples (net = profit - fee)
assert f({"winning_status": "profit", "profit": 104.00, "fee": 1.27}, 100.0, "2026-12-12") == 102.73
assert f({"winning_status": "profit", "profit": 27.37, "fee": 0.36}, 30.11, "2026-12-11") == 27.01
assert f({"winning_status": "loss", "profit": 0, "fee": 3.98}, 339.0, "2026-12-12") == -342.98
# before Dec 10 the fee field reads 0 but 2% of gains was debited at the wallet: it must stay
assert f({"winning_status": "profit", "profit": 164.18, "fee": 0}, 220.0, "2026-11-29") == round(164.18 * 0.98, 2)
assert f({"winning_status": "loss", "profit": 0, "fee": 0}, 50.0, "2026-11-29") == -50.0
# no fee field at all: keep the 2% assumption rather than treat a missing field as a zero fee
assert f({"winning_status": "profit", "profit": 100.0}, 100.0, "2026-12-12") == 98.0
assert f({"winning_status": "push", "fee": 0}, 10.0, "2026-12-12") == 0.0
print("test_tracker_px_fee: OK")

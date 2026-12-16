"""Dec 16: ProphetX certified CLV is netted on ProphetX's own settled record: no fee before Dec 10, then 0.025 x contracts x
p x (1-p) win or lose. The three charged trades reproduce their fees to the cent."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import executed_clv as X
dec = lambda am: 1 + (am / 100 if am > 0 else 100 / -am)
for am, stake, fee in ((-110, 30.11, 0.36), (-113, 339.0, 3.98), (104, 100.0, 1.27)):
    d = dec(am); p = 1 / d; contracts = stake * d
    assert abs(X.PX_FEE_COEF * contracts * p * (1 - p) - fee) < 0.01, (am, fee)
assert abs(X.px_actual_net(1.9, "2026-12-09") - (1 + 0.9 * 0.98)) < 1e-12   # 2% of gains via wallet Fees rows
assert X.px_actual_net(1.9, "2026-12-10") < 1.9
print("test_px_actual_fee: OK")

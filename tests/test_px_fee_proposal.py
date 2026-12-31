"""Dec 31 (Peter: "We need to fix this to make sure we are on the same page"): one fee per venue, by date. The shared table
(exchange_lag, clv_std), the Bets Board copy, the big-money alerts and the live bot's own table must all agree, and a bet
placed before a fee started is graded without it."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import exchange_lag as el, clv_std as cs, board_build as bb, liquidity_monitor as lm, sharp_monitor as sm, clv_basis as cb
from datetime import datetime
dec = lambda am: 1 + (am / 100 if am > 0 else 100 / -am)
near = lambda a, b, tol=1e-9: abs(a - b) < tol
for am, stake, fee in ((-110, 30.11, 0.36), (-113, 339.0, 3.98), (104, 100.0, 1.27)):      # ProphetX's own settled record
    d = dec(am)
    assert abs(stake * d / el.eff("prophetx", d, league="NBA") - stake - fee) < 0.02, (am, fee)
for am in (-300, -150, -110, 100, 145, 260):
    d = dec(am)
    for b, k in (("novig", "novig.us"), ("prophetx", "prophetx"), ("kalshi", "kalshi")):
        want = dec(sm.net(am, b))
        for lg in ("NBA", "NHL"):
            assert near(el.eff(k, d, league=lg), want), (b, am, lg)
            assert near(cs.net_dec(b, d, league=lg), want), (b, am, lg)
            assert near(bb.after_fee_dec(b, 1 / d, lg), want), (b, am, lg)
        assert near(lm.eff_cost(b, 1 / d), 1 / want, 6e-5), (b, am)
d = dec(-110)
assert near(el.eff("novig.us", d, maker=True), d), "a resting Novig bid pays no fee"
for old in ("2026-11-20", "2026-11-20T18:00:00Z"):                                          # older bets keep the fee they paid
    assert near(el.eff("novig.us", d, when=old), d) and near(bb.after_fee_dec("novig", 1 / d, when=old), d)
    assert near(el.eff("prophetx", d, league="NBA", when=old), 1 + (d - 1) * .98) and near(bb.after_fee_dec("prophetx", 1 / d, "NBA", when=old), 1 + (d - 1) * .98)
for new in ("2026-12-10T16:14:07Z", "2026-12-11", "2026-12-31T16:00:00+00:00"):
    assert el.eff("novig.us", d, when=new) < d and near(el.eff("prophetx", d, when=new), el.eff("prophetx", d))
assert el.eff("novig.us", d, when="2026-12-05") < d and el.eff("prophetx", d, when="2026-12-05") > el.eff("prophetx", d)
assert el.PX_TRADE_FROM == cb.PX_PER_TRADE_FROM and el.PX_ACTUAL_COEF == cb.PX_PER_TRADE_COEF == sm.PX_TAKER and el.TAKER["novig.us"] == sm.NOVIG_TAKER
assert near(datetime.fromisoformat(el.PX_TRADE_FROM.replace("Z", "+00:00")).timestamp(), sm.PX_FEE_FROM, 1)
print("test_px_fee_proposal: OK")

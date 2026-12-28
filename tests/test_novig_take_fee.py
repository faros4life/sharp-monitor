"""Dec 28 (Peter: "Odds screen and bot need to know and my alerts"): Novig's take fee, 0.03 x p x (1-p) per $1 of payout.
Takes pay it, resting bids do not, and alerts logged before the fix are not restated."""
import os, re, sys
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."); sys.path.insert(0, ROOT); os.chdir(ROOT)
import sharp_monitor as sm, exec_evidence as ee, executor as ex, misprice_paper as mp, misprice_live as m
n = f = 0
def ok(name, c, x=""):
    global n, f
    n += 1; f += not c; print(("ok   " if c else "FAIL ") + name, "" if c else x)
near = lambda a, b, e=1e-6: abs(a - b) < e
ok("even money costs 0.75c, 1.5% of the stake", near(sm.novig_net(.5), .5075))
ok("37c take = 1.89% of the stake (the Dec 9 wallet debit)", near((sm.novig_net(.37) / .37 - 1) * 100, 1.89, .005))
ok("net and gross are inverses", all(near(sm.novig_gross(sm.novig_net(p / 100)), p / 100) for p in range(3, 98)))
ok("alert price: +100 on Novig is about -103 after the fee", round(sm.net(100, "novig")) == -103, sm.net(100, "novig"))
ok("Hard Rock still has no fee", sm.net(-110, "hardrockbet") == -110)
T = sm.NOVIG_FEE_FROM
ok("a logged alert from before the fix keeps its price", sm.net_log({"book": "novig", "price": 100, "t": T - 1}) == 100 and sm.net_log({"book": "novig", "price": 100}) == 100)
ok("a new one carries the fee", round(sm.net_log({"book": "novig", "price": 100, "t": T + 1})) == -103)
js = open("odds/index.html").read()
ok("odds screen page uses the same rate", float(re.search(r"TAKER=\{[^}]*novig:([\d.]+)", js).group(1)) == sm.NOVIG_TAKER)
ok("order rows record the rate: 0.03 take, 0 resting", (ex.fee_meta("novig")["fee_coef"], ex.fee_meta("novig", maker=True)["fee_coef"]) == (sm.NOVIG_TAKER, 0.0))
b = ee.fix_dollars({"novig": {"status": "ok", "buy_levels": [{"american": 104, "dollars": 100}, {"american": 100, "dollars": 900}]}}, 101)
ok("alert money counts only offers still good after the fee", b["novig"]["dollars_at_alert_price_or_better"] == 100, b)
PX, NV = {"book_key": "prophetx"}, {"book_key": "novig"}
L = [(1.5, .525, "alert line")]
see = lambda *o: {1.5: {"offers": list(o), "oid": "x", "mid": "m"}}
one = lambda a, *o: m.plan(L, see(*o), 1.0, a)[0]
o = one(PX, (.515, 5000.0)); ok("cheap enough after the fee: taken, inside the limit", o["takes"] and sm.novig_net(o["p"]) <= .525 + 1e-9 and o["p"] >= .515, o)
o = one(PX, (.525, 5000.0)); ok("an offer AT the after-fee limit is too dear: bid one step under it", not o["takes"] and near(o["p"], .52), o)
o = one(PX, (.54, 5000.0)); ok("nothing near: the resting bid keeps the full price", not o["takes"] and near(o["p"], .525), o)
o = one(PX); ok("empty book: same", not o["takes"] and near(o["p"], .525), o)
o = one(NV, (.525, 5000.0)); ok("a Novig alert is taken at the price it showed", o["takes"] and near(o["p"], .525), o)
a = {"book_key": "novig", "bet": "Under 220.5 (-111)", "price": -111, "price_after_fee": round(sm.net(-111, "novig")), "sport": "NBA", "game": "Oklahoma City Thunder @ New Orleans Pelicans", "kind": "tot"}
ok("a Novig alert is bid at its own price, not the after-fee one", near(m.limits(a)[2][0][1], .525), m.limits(a)[2])
ok("no take past -130 after the fee", all(sm.novig_net(m.take_cap(x, .565)) <= mp.prob(-130) + 1e-9 for x in (PX, NV)))
legs, left = mp.take([(.52, 1000.0)], .525, 1.0, fee=True)
ok("paper bot: a 52.0% offer costs 52.7% to take, past a 52.5% limit", not legs, legs) if sm.novig_net(.52) > .526 else None
ok("paper bot: a resting fill pays no fee", mp.take([(.525, 1000.0)], .525, 1.0)[0][0][0] == .525)
print(f"{n - f} passed, {f} failed"); sys.exit(1 if f else 0)

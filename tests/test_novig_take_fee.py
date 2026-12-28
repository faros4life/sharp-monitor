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
T, X = sm.NOVIG_FEE_FROM, sm.PX_FEE_FROM
import datetime as dt
ok("dates: Novig Dec 1, ProphetX Dec 10 16:14:07 UTC", (dt.datetime.fromtimestamp(T, dt.timezone.utc).isoformat(), dt.datetime.fromtimestamp(X, dt.timezone.utc).isoformat()) == ("2026-12-01T00:00:00+00:00", "2026-12-10T16:14:07+00:00"))
import book_check as bc, clv_basis as cb, clv_ledger as cl, tracker_build as tb, live_ledger as ll
tk = 236 / 431.04
ok("ProphetX: Peter's Dec 26 NHL ticket paid $2.67", near(sm.PX_TAKER * tk * (1 - tk) * 431.04, 2.67, .01))
ok("ProphetX: monitor, book check and bot agree, NHL or not", all(round(sm.net(a, "prophetx", lg)) == bc.px_after_fee(a) and near(sm.am_to_prob(sm.net(a, "prophetx")), m.px_net(mp.prob(a)), 1e-9) for a in (-180, -121, 104, 150) for lg in ("NHL", "NBA")))
ok("ProphetX alert logged before Dec 10 keeps 2% of winnings", round(sm.net_log({"book": "prophetx", "price": 150, "t": X - 1})) == 147 and near(sm.net_log({"book": "prophetx", "price": 150, "t": X + 1}), sm.net(150, "prophetx")))
def fill(lag, qty=40000, cost="200", day=(2026, 12, 5), w="sub"):
    t = int(dt.datetime(*day, 12, tzinfo=dt.timezone.utc).timestamp() * 1000); h = f"{t:012x}"
    return {"orderId": f"{h[:8]}-{h[8:]}-7000-8000-000000000000", "ts": t + int(lag * 1000), "qty": qty, "cost": cost, "wallet": w, "marketId": "k", "outcomeId": "o", "clientId": "c"}
ok("a take of $200 to win $200 paid $3.00", near(tb.novig_take_fees([fill(1)])[("sub", "k", "o")], 3.0))
ok("a resting fill and a November take paid nothing", not tb.novig_take_fees([fill(60)]) and not tb.novig_take_fees([fill(1, day=(2026, 11, 30))]))
ok("two takes on one bet add up", near(tb.novig_take_fees([fill(1), fill(2)])[("sub", "k", "o")], 6.0))
ok("ledger: Novig take graded net", near(ll.net_dec("novig", 2.0, .03), 1 / .5075) and ll.net_dec("novig", 2.0, 0.0) == 2.0)
ok("ledger: ProphetX dated", near(ll.net_dec("prophetx", 2.0, None, "2026-12-20T00:00:00Z"), cb.px_per_trade(2.0)) and near(ll.net_dec("prophetx", 2.0, None, "2026-12-01T00:00:00Z"), 1.98))
ok("CLV ledger price fallback dated", near(cl.eff_dec({"book": "ProphetX", "price": 100, "placed": "2026-12-20"}), cb.px_per_trade(2.0)) and near(cl.eff_dec({"book": "ProphetX", "price": 100, "placed": "2026-11-20"}), 1.98))
ok("the alert's size is the bot's size", mp.BOT_RISK == ex.MISPRICE_UNIT)
ok("a logged alert from before the fix keeps its price", sm.net_log({"book": "novig", "price": 100, "t": T - 1}) == 100 and sm.net_log({"book": "novig", "price": 100}) == 100)
ok("a new one carries the fee", round(sm.net_log({"book": "novig", "price": 100, "t": T + 1})) == -103)
js = open("odds/index.html").read()
ok("odds screen page uses the same rate", float(re.search(r"TAKER=\{[^}]*novig:([\d.]+)", js).group(1)) == sm.NOVIG_TAKER and float(re.search(r"TAKER=\{prophetx:([\d.]+)", js).group(1)) == sm.PX_TAKER and "WINFEE" not in js)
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

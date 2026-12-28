"""Dec 24: MISPRICE bot on paper - size, limits, hook, take, rest, pull, fills, grading. No network, no order path."""
import os, sys
from datetime import datetime, timedelta, timezone
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."); sys.path.insert(0, ROOT); os.chdir(ROOT)
import exec_evidence as ee, misprice_paper as m
f = 0
def ok(n, c, x=""):
    global f
    f += not c; print(("ok   " if c else "FAIL ") + n, "" if c else x)
G = "Oklahoma City Thunder @ New Orleans Pelicans"
A = {"bet": "Oklahoma City Thunder +1.5 (-111)", "sport": "NBA", "price": -111, "price_after_fee": -114, "game": G, "kind": "spr", "book_key": "novig",
     "start_utc": "2026-12-25T01:00:00Z", "alert_utc": "2026-12-24T16:00:00Z", "edge_pct": 5.6}
near = lambda a, b, e=.02: abs(a - b) < e
ok("size: to win 200 at minus, risk 200 at plus", near(m.risk_full(m.prob(-111)), 222) and m.risk_full(m.prob(113)) == 200 and near(m.risk_full(.5), 200))
mt, sd, o = m.options(A)
ok("hook is in our favour, half-number lines only, capped at -130", [x[0] for x in o] == [1.5, 2.5] and o[1][1] > o[0][1] and o[1][1] <= m.prob(-130) + 1e-9, o)
u = m.options(dict(A, bet="Over 6 (+104)", sport="NHL", price=104, price_after_fee=104, game="Boston Bruins @ New York Islanders", kind="tot"))[2]
ok("whole-number total hooks the right way", [x[0] for x in u] == [6.0, 5.5], u)
ok("text at the hook line", m.text_at(A, 2.5) == "Oklahoma City Thunder +2.5 (-111)" and m.text_at(dict(A, bet="Under 6.5 (-113)"), 7.5) == "Under 7.5 (-113)")
L = {}
m.ladder = lambda a, line, novig: L.get(line)
S = lambda pl, pp, po, hr=None: {"games": [{"away": G.split(" @ ")[0], "home": G.split(" @ ")[1], "start": A["start_utc"], "books": {
    "pinnacle": {"s": {G.split(" @ ")[0]: [pl, pp], G.split(" @ ")[1]: [-pl, po]}}, **({"hardrockbet": {"s": {G.split(" @ ")[0]: hr}}} if hr else {})}}]}
L = {1.5: [(.52, 111.0), (.526, 0.5), (.54, 5000)]}
r = m.open_order(A, None, S(-1, 103, -115), "t0")
ok("takes at the limit or better only, rests the balance at the limit", len(r["legs"]) == 1 and near(r["legs"][0]["p"], m.sm.novig_net(.52), 1e-9) and near(r["left"], 1 - 111 / m.risk_full(m.sm.novig_net(.52))) and r["rest"]["line"] == 1.5 and near(r["rest"]["p"], .525, .001) and r["state"] == "resting", r)
L = {2.5: [(.545, 5000), (.60, 9999)]}
h = m.open_order(A, None, None, "t0")
ok("alert line gone: takes the hook at the converted price, one unit only", h["state"] == "filled" and h["legs"][0]["line"] == 2.5 and near(sum(x["share"] for x in h["legs"]), 1) and h["legs"][0]["dollars"] == m.risk_full(m.sm.novig_net(.545)), h)
L = {2.5: [(.60, 9999)]}
ok("hook too dear: rests there, takes nothing", (lambda x: not x["legs"] and x["rest"]["line"] == 2.5)(m.open_order(A, None, None, "t0")))
L = {}
now = datetime(2026, 12, 24, 17, tzinfo=timezone.utc)
w = m.open_order(A, None, None, "t0"); ok("nothing listed: waits", w["state"] == "waiting for the line")
ok("still not listed: keeps waiting", m.work_wait(w, A, None, S(-1, 103, -115), now)["state"] == "waiting for the line")
L = {1.5: []}
ok("edge gone while waiting: no bid", m.work_wait(w, A, None, S(3, -110, -110), now)["state"] == "waiting for the line")
b = m.work_wait(w, A, None, S(-1, 103, -115), now); ok("line appears: bid goes out at the limit", b["state"] == "resting" and b["rest"]["line"] == 1.5 and near(b["rest"]["p"], .525, .001) and b["seen_utc"] == "t0", b)
L = {}
ok("never listed: ends 30 min before the start", m.work_wait(dict(w), A, None, S(-1, 103, -115), ee.ts(A["start_utc"]) - timedelta(minutes=20))["state"] == "line never listed")
B = dict(A, bet="Buffalo Bills -2.5 (-120)", sport="NFL", price=-120, price_after_fee=-123, game="Buffalo Bills @ Miami Dolphins")
L = {-1.5: []}
z = m.open_order(B, None, None, "t0"); ok("NFL, no hook value: still bids the better line at the alert price", z["state"] == "resting" and z["rest"]["line"] == -1.5 and near(z["rest"]["p"], .54, .001), z)
L = {}
L = {1.5: [(.50, 40.0)]}
m.work_rest(r, A, None, S(-1, 103, -115), now)
ok("resting bid fills from offers, at the bid's own price", r["legs"][-1]["how"] == "rest" and near(r["legs"][-1]["p"], .525, .001) and r["left"] < .5, r["legs"])
n = len(r["legs"]); m.work_rest(r, A, None, S(3, -110, -110), now)
ok("pulled when Pinnacle moves back, no fill while pulled", r["rest"]["up"] is False and len(r["legs"]) == n and "pulled" in r["events"][-1][1], r["events"])
m.work_rest(r, A, None, None, now); ok("Pinnacle unreadable: stays pulled", r["rest"]["up"] is False)
m.work_rest(r, A, None, S(-1, 103, -115), now); ok("put back when the edge returns, live from the next look", r["rest"]["up"] and len(r["legs"]) == n)
m.work_rest(r, A, None, S(-1, 103, -115), ee.ts(A["start_utc"]) - timedelta(minutes=29)); ok("ends 30 min before the start", r["state"] == "part filled, rest expired")
class F: result_named = staticmethod(lambda *a: "W")
ok("graded at each leg's own price", m.grade(r, F) and near(r["profit"], sum(g["dollars"] * (1 / g["p"] - 1) for g in r["legs"]), .05) and r["risk"] <= 223)
x = m.extra_lines(A, S(-1, 103, -115, [1.5, -105])); ok("alert lines: size, hook, Hard Rock manual", x[0] == "Size: risk $250 to win $219" and "+2.5" in x[1] and x[2] == "PLAY MANUAL - HARD ROCK has +1.5 (-105)", x)
ok("Hard Rock worse than our price: not shown", len(m.extra_lines(A, S(-1, 103, -115, [1.5, -115]))) == 2)
src = open("misprice_paper.py").read(); ok("no path to an order", "import executor" not in src and "book_live" not in src and "place(" not in src)
R = {"lead_bucket": "4-12h", "bet": A["bet"], "pricing_venue": "novig", "alert_price": -111, "alert_price_after_fee": -111, "edge_pct": 5.6, "start_utc": A["start_utc"],
     "lead_h": 9.0, "game": G, "sport": "NBA", "pricing_venue_reading": {"status": "ok", "exact_line": True, "dollars_at_alert_price_or_better": 3000}, "bot_lines": x}
print(ee.push_text(R))
sys.exit(1 if f else 0)
